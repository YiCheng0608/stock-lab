<!-- owns: 研究 DB、歷史回補的執行方式 -->
# 研究 DB：歷史回補到各來源最早可得

策略研究要用比正式 DB（個股從 2024-09-30 起）更長的歷史，所以另建一份**研究 DB**，把資料補到各官方來源最早可得的日子（[各來源最早可得](../DATA_SOURCES.md#各來源最早可得)）。依據是 [#692 決定](https://github.com/YiCheng0608/stock-lab/issues/692#issuecomment-6873818646)：研究 DB 與正式 DB 分開存放（D1 選 B）、全部補到最早、回補時每個 host 間隔 ≥ 3 秒、2012 年以前的月營收與季報不補。

- **不是正式資料**：正式 DB、daily、scheduler 都不動，正式環境不設定下面的變數。研究 DB 由工程師在任務容器裡建、補、讀，不需要統籌的正式 DB 允許規則。
- **研究工具怎麼讀**：`tools/research/*` 本來就是 `--db <副本>`，直接指向研究 DB 的 `stock.db`；要用回補的範圍時，以 `--segment` 指定探索與驗證段（`feature_evidence.py`、`portfolio_research.py`，見下文）。

## 位置與設定

| 項目 | 值 |
| --- | --- |
| volume | `stock-lab-research`（容器內 `/data`：`stock.db`、`raw/`、`locks/`、`logs/`）；跟正式的 `stock-lab_stock-data` 分開，維護模式與鎖也是這個 volume 自己的 |
| `STOCK_DATA_DIR` | `/data` |
| `STOCK_SESSION_BASIS_START` | `2004-02-11`：個股歷史起點（`app.coverage.SESSION_BASIS_START`，交易日基準、回補 `target_met`、score dates 都從這天起） |
| `STOCK_INDEX_HISTORY_START` | `2004-02-01`：指數日 K 回補的下限（`worker.index_bars.HISTORY_START`），不能晚於上一列 |
| `STOCK_HISTORY_CREATE_UNMATCHED` | `1`：collect 遇到行情表有、DB 沒有的普通股或 ETF 代號時，直接建標的並寫入日線（下節），不記 `unmatched_bar` |

三個變數由 [`app.history_settings`](../../backend/app/history_settings.py) 在程序載入時讀一次。沒設定（或空白）時，就是正式環境的 2024-09-30、2023-09-01 與「不建標的」，由 `backend/tests/test_history_start.py` 驗證。日期只能比預設早，格式不對或比預設晚時，程序起不來。

### 讀壓縮 JSON 欄的 SQL

[JSON 分階段壓縮](CLI.md#sqlite-json-分階段壓縮)啟用後，`json_storage.COLUMNS` 的 11 欄（`ingestion_runs.metadata_json`、季報與月營收的 `data_json`、`events.details_json` 等）可能存成 BLOB。本文的 SQL 一律寫 `sl_json(<欄>)`，例如 `json_extract(sl_json(metadata_json), '$.market')`；階段 0 的一般 JSON 文字經 `sl_json` 原樣回傳，啟用前後同一句都能跑。`sl_json` 由 `app.json_storage.json_reader` 註冊，sqlite3 CLI 沒有這個函式（直接對 BLOB 套 JSON 函式會報 malformed JSON），所以用下面的入口跑。

### 讀研究 DB 的入口

讀研究 DB 一律用 [`tools/research/read_db.py`](../../tools/research/read_db.py)（[#1865](https://github.com/YiCheng0608/stock-lab/issues/1865)），不自己寫連線：

```bash
# 換值：IMG＝含 #1865 的 backend image（較舊的 image 在 "$IMG" 前加 -v "$PWD/tools/research/read_db.py":/app/tools/research/read_db.py:ro）
RO=(--rm -i --network none -v stock-lab-research:/data:ro)
# SQL 檔：一或多句，各句以 ; 結尾，可含 -- 註解；欄位以 | 分隔，每句之後空一行
MSYS_NO_PATHCONV=1 docker run "${RO[@]}" "$IMG" python -B tools/research/read_db.py --sql - < <SQL 檔>
# Python 腳本：連線是全域變數 con，- 後面的參數在 sys.argv，結束碼照腳本的
MSYS_NO_PATHCONV=1 docker run "${RO[@]}" "$IMG" python -B tools/research/read_db.py --py - <參數> < <腳本.py>
```

- 研究 volume 以 `:ro` 掛，不和回補搶寫入；先 `docker ps` 確認沒有 `research-*` 在跑。連線已註冊 `sl_json`、設 `query_only`；DB 預設 `/data/stock.db`，別的路徑加 `--db`（寫在 `--py` 前面）。
- 會寫的程式正常結束、又是最後一個關閉的連線時，SQLite 會收掉 `-wal`、`-shm`，之後在 `:ro` 掛載上直接以 `mode=ro` 開會報 `unable to open database file`。入口用 `copy_db.py` 的 `open_read_only`（[#486](https://github.com/YiCheng0608/stock-lab/issues/486)）：開不了、旁邊又什麼檔都沒有時，主檔就是完整的 DB，才以 `immutable=1` 讀。
- 開不了而旁邊有 `-wal`、`-shm` 或 `-journal` 時不讀，exit 1，stderr 寫原因與下一步：確認沒有寫入者後，同一個命令拿掉 `:ro` 再跑（連線仍是唯讀）。不要手動刪或建這些檔，也不要自己加 `immutable=1`：會漏掉 `-wal` 裡的列，而且不報錯。
- 以 `immutable=1` 讀的途中有程式開了 DB（旁邊多了檔，或主檔的修改時間、大小變了）也 exit 1，那次的輸出不能用，重跑。
- `tools/research` 的工具以 `evidence_lib.connect_read_only`（或 `regime_report.connect_read_only`）開 DB，兩者都呼叫 `read_db.connect`，規則同上（[#1881](https://github.com/YiCheng0608/stock-lab/issues/1881)）：沒有 `-shm` 也能讀，不必自己換連線。以 `immutable=1` 讀時，每次關閉連線、同一次執行再開同一個 DB、程式結束時還有沒關的連線，都核對 DB 有沒有被動過；動過就 exit 1，stderr 寫 `Do not use the output`，已經寫出的檔也不能用。最後一個連線關閉之後才動的不算。
- 還沒走這條規則的是 `backtest_baseline.orm_session`（[決定](https://github.com/YiCheng0608/stock-lab/issues/1881#issuecomment-8044149522)）：`three_zone_preview` 凍結的 `definitions_sha256` 含它的原始碼，改了就要重新凍結。
  - 會碰到的工具：`backtest_baseline`（`rebuild_range`，`hold_grid`、`entry_compare` 共用）、`same_pool_compare`、`perf_panel`、`round58_research`～`round60_research`、`three_zone_preview`、`forward_watch`。以 `:ro` 掛研究 volume、旁邊沒有 `-shm` 時，走到那一步會報 `unable to open database file` 並以非 0 結束。`backtest_baseline`、`hold_grid`、`entry_compare`、`round58_research` 等平常就是這樣跑的，起跑前先看旁邊有沒有 `-shm`；讀可寫的副本不會碰到。
  - 怎麼繞：讀副本（[`copy_db.py`](LOCAL.md#取正式-db-的唯讀副本)）；或照 `momentum_baseline.reading` 的寫法，在執行期間把 `orm_session` 換成經 `read_db.connect` 開的連線（只換 `connect_read_only` 沒有用）。`three_zone_preview` 會核對這個函式的雜湊，只能讀副本。
  - 什麼時候改：`three_zone_preview` 因為別的原因要換版本時，一併改 `orm_session`。
- 其他自己開連線的既有工具與理由列在 `tools/ci/stock_lab_checks.py` 的 `RESEARCH_OWN_URIS`。其中 `industry_members.py build --research-db` 也是在 `:ro` 掛載上讀研究 DB，遇到同樣的錯誤時讀副本（`industry_members_later.py build` 已改走 `read_db.connect`，不受影響）。
- 文件與工具再寫回「`:ro` 掛研究 volume、又自己以 `mode=ro`／`immutable=1` 開」由 CI 擋；`tools/research` 的新工具自己以 `mode=ro`／`immutable=1` 開 DB 也一樣（[GUARDRAILS](../GUARDRAILS.md#規則與強制手段)）。
- 改資料的 SQL（例如季營收的回退）也要用註冊了 `sl_json` 的連線跑（不加 `:ro`、不加 `mode=ro`，照研究庫單一寫入者規則）；`json_remove(sl_json(data_json), …)` 寫回的是一般 JSON 文字，讀取照樣正常，要再壓縮就照 CLI.md 逐表轉換。
- 程式裡直接讀這 11 欄的 SQL 由 `backend/tests/test_json_sql_reads.py` 擋（[GUARDRAILS](../GUARDRAILS.md#規則與強制手段)）；文件裡的 SQL 不在掃描範圍，新寫的照本節。

## 下市與轉板的標的

研究 DB 由正式 DB 的副本開始，只有現存的標的與 2024 年以來的少數下市股；往前回補時，行情表裡早已下市或轉板的公司都不在 `instruments` 裡。不處理的話，它們的日線會被丟掉，每批還會多一列 `unmatched_bar`，長歷史上的結論就有倖存者偏差。設 `STOCK_HISTORY_CREATE_UNMATCHED=1` 時，collect 對這種代號照 `instruments repair --include-delisted` 的規則建標的（`pipeline.create_history_instrument`）：

- 名稱取自那份行情表；ETF 代號建成 `etf`，其他建成 `stock`。
- 另一交易所有同代號的標的時標 `transferred`（轉板），否則標 `delisted`。
- 每個新標的寫一列 `data_quality`（`entity_type=instrument_status`），記建立的日子與 raw id；collect run 的 metadata 列在 `history_instruments_created`。日線、籌碼照一般規則寫入。

已知限制：

- **代號重用**：一個代號下市多年後分配給別家公司時，兩家的日線會接在同一個標的上，這裡分不出來。#702 批 5 後依中斷與名稱稽核，找到 3 段重用：TWSE 2432、TPEx 6130、TPEx 4415（[6915084041](https://github.com/YiCheng0608/stock-lab/issues/702#issuecomment-6915084041)）。DB 不改，研究工具用[日線排除清單](#研究工具的日線排除清單)排除。
  - **上市舊頁的名稱是今天的名稱**：TWSE 舊的 `MI_INDEX`，「證券名稱」寫的是這個代號**現在**的名稱，和 MOPS 舊彙總頁一樣，是用今天的資料重產的。例如 2008-08-25 的頁上，2432 寫「倚天酷碁-創」，但倚天酷碁 2023-05-31 才上市。
  - 所以上市段落不能用前後名稱判斷代號重用，要看中斷期間有沒有籌碼列、收盤價是否連續。上市 2013 年以前另有 4 段中斷，用這兩點判斷是同一家（[6915138263](https://github.com/YiCheng0608/stock-lab/issues/702#issuecomment-6915138263)）。
  - 上櫃舊頁 `dailyQuotes` 印的是當時的名稱，例如 6130 從「亞全」變成「基因」。
- **轉板是兩個標的**：上櫃轉上市（與上市轉上櫃）的公司，舊交易所那個標 `transferred`，新交易所是另一個標的，DB 裡日線不接；配對數與銜接見[轉板標的的銜接（#1645）](#轉板標的的銜接1645)，研究工具載入時接起來的選項見[研究工具的轉板銜接](#研究工具的轉板銜接1648)。
- **產業與族群成員**：新建的標的沒有產業成員列，族群相關的研究不含它們。2026-09-08 以前有效的 `group_memberships`（`official_industry`）舊列不能當歷史分類：`valid_from` 是上市日（現行分類往回填），2026-09-07 整批換 id 前的族群標籤是錯的（[#773 決定](https://github.com/YiCheng0608/stock-lab/issues/773#issuecomment-6894054847)）。研究用的當時分類見[官方產業的逐月成員表](#官方產業的逐月成員表)。
- **除權息**（[#821](https://github.com/YiCheng0608/stock-lab/issues/821)）：
  - **上市 2005-01-24 以前的除權**：`TWT49UDetail` 對這段的含權列都回「無相關資料」，2005-01-25 起才有明細。這些事件照樣寫入，但現金股利、配股率留空，`details_json.factor_source` 是 `twt49u_reference`。還原因子用 `TWT49U` 的 `除權息參考價／除權息前收盤價`，和欄位推得出的因子是同一種官方比值，所以還原價、報酬、指標都不受影響；只有個股頁的除權息清單看不到拆分。例外是參考價與前收盤價差在 0.02 元內的列，因子照用 1：370 列裡只有 2343 精業 2004-12-20（10.50／10.49，差不到 0.1%）。2004-02-11～2005-01-24 共 370 列（2004 年 367、2005 年 3，[AC-1](https://github.com/YiCheng0608/stock-lab/issues/821#issuecomment-6916456620)）。
  - **2009 年以前有員工紅利轉增資的除權列**（[#891](https://github.com/YiCheng0608/stock-lab/issues/891)）：
    - **原因**：98-01-01 以前的官方參考價把員工紅利轉增資也算成配股（[寫入防呆](../DATA_SOURCES.md#寫入防呆)）。#891 以前的程式擋下的列共 997 列（三欄寫成 null）：其中 989 列是員工紅利造成，另外 8 列原因不同（下表）。997 列依市場與年分是上市 2005～2008 年 818 列、上櫃 2007～2008 年 178 列、上市 2018 年 1 列。
    - **影響**：價格因子本來就用官方 `除權息參考價／除權息前收盤價`，還原價不受影響；受影響的是只讀欄位的 V3 `cash_yield_12m`（[evidence 第五輪](../spec/evidence.md#第五輪v1v3)）。
    - **補法**：#891 的防呆把這 989 列判為通過，對 2005-01-25～2008-12-31 重跑 `corporate-actions sync --apply` 一次，寫回來源印的股東欄位。這些列的因子固定用官方比，要逐列和補前相同（#891 AC-2），所以不跑 `rebuild`。
    - **研究 DB 的寫入結果**（2026-11-21，run 8886，image 是 PR #894 head `7faa2c1e`）：
      - dry-run 與 `--apply` 都是 `changed_rows` 989、`new_rows` 0，其餘 1,585 列 `unchanged`。`factor_mismatches` 是下表上市 2005 年 2 列加上櫃 5 列。
      - 寫入後對同一區間跑 `corporate-actions check`，2,574 列裡不符的也是這 7 列。
      - 補前、補後全列 31,221 列逐列算因子，最大差 0，三欄有變的是 989 列（[#891 AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/891#issuecomment-7052720250)）。
      - 寫入後研究 DB 三欄都是 null 的列剩 368 列：360 列是 `twt49u_reference`，另外 8 列在下表。
      - V3 的 `--coverage-only` 中，「窗口內有三欄都是 null 的列」2008 年 0／8,971、2009 年 102／146,889（約 0.07%），2018 年 3／109,430（2723），其他年 0（[AC-4 回報](https://github.com/YiCheng0608/stock-lab/issues/891#issuecomment-7052791150)）。
    - **剩下 8 列**，三欄仍是 null，原因都不是員工紅利：

      | 列 | 原因 |
      | --- | --- |
      | 上市 3142 2005-09-01、3050 2005-10-07 | 官方的配股比欄位少（e −0.0101、−0.0032），原因未明 |
      | 上櫃 6156 2007-12-17 | 除權（權值 1.35），但來源的每仟股無償配股與現金都是 0，沒有配股率 |
      | 上櫃 6266 2008-09-03、5488 2008-09-15、5210 2008-09-18、5475 2008-11-07 | 官方的配股比欄位少（e −0.003～−0.012，差 0.021～0.035 元），原因未明 |
      | 上市 2723 2018-06-21 | 沒有員工紅利；明細印每千股 104 股，`權值+息值` 推得 104.34 股，差 0.0999 元 |

      上市 2005 年那兩列早於 V3 的窗口，其餘 6 列在窗口內（2007-12-02～2019-12-31）。
  - **上櫃 2007-04-23～2007-11-30 沒有除權息事件**：TPEx `exDailyQ` 在 2007-12 以前都回空表，舊版網址也只回當期。研究 DB 的上櫃日線卻從 2007-04-23 開始，所以這段上櫃日線在除權息日會假跌（2007-07、08 是除權息旺季）。研究工具不讀這段上櫃日線（[日線排除清單](#研究工具的日線排除清單)，[#821 決定](https://github.com/YiCheng0608/stock-lab/issues/821#issuecomment-6917103976)）。 MOPS 舊站的「公司股利分派公告資料彙總表」（`t108sb27`）有這段的除權、除息交易日與配發內容，但它只收現在還在的公司：2007 年有日線的 547 檔上櫃普通股裡，之後下市的 100 檔一檔都不在表裡（[查證](https://github.com/YiCheng0608/stock-lab/issues/821#issuecomment-6916792081)）。而且它是公告，沒有官方參考價可以核對因子，所以沒有用它補。
- **月營收**：MOPS 的 `t21sc03` 頁只列今天的公司，回補不到下市股的任何一個月。轉板公司上櫃那幾年的月份則接在上市標的上（[#781 AC-1](https://github.com/YiCheng0608/stock-lab/issues/781#issuecomment-6894356247)）。[#782](https://github.com/YiCheng0608/stock-lab/issues/782) 補其中補得到的部分，規則見 [DATA_SOURCES 的下市與轉板公司的月營收](../DATA_SOURCES.md#下市與轉板公司的月營收)：
  - **轉板**：`revenue transfers --apply` 把上櫃標的範圍內的月份從上市標的複製過來（0 個請求）。2026-11-15 在研究 DB 副本上實測（日線從 2017-03 起）：21 檔都通過同一家公司的核對，寫 1,360 列，重跑全部 `unchanged`，和上市標的逐列比對沒有不同。批 3～5 把日線往前補之後要再跑一次，補上新增的月份。
  - **下市股**：`revenue company-classify`，接著 `revenue company-backfill`，用 MOPS 單一公司查詢，只有仍公開發行的公司查得到。破產、合併消滅等「不繼續公開發行」的公司補不到，這部分的缺口會留下來，偏差方向仍對假設有利。等 #702 批 4 建完標的再發請求，請求數先貼在執行單，經統籌核准才補。
  - **怎麼跑**：三個命令都要 `research-db.json`，沒有就 exit 2；請求間隔、不發的時段、中止條件都寫在 DATA_SOURCES。研究 DB 同時只有一個 writer，由回補執行單（#702）的工程師在批次之間代跑，用 `--max-requests` 切成小段；被時段或失敗中止時 exit 2（`partial`），重跑接續。
  - **分類與 backfill**（[DATA_SOURCES 的下市股分類](../DATA_SOURCES.md#下市與轉板公司的月營收)）：`company-classify` 把每檔分成 `found`、`not_public`、`delisted_notice`（「該 … 上市公司已下市！」）、`foreign_exempt`（「外國發行人免申報本項資訊」）、`no_data`（「查無資料」「資料庫中查無需求資料。」）、`name_mismatch`。只有 `found` 由 `company-backfill` 補，其他各類都不發請求，`company-backfill --plan` 的 `classes` 列出各類檔數。固定頁面不算失敗；KY 的雙幣別表讀新台幣那欄（[#854](https://github.com/YiCheng0608/stock-lab/issues/854)）。
  - **run 8795 的重跑**（2026-11-20 01:36–01:49，`partial`，連續 3 次失敗停在 3697）：用 #854 的程式在研究 DB 副本重讀這次存下的 141 個回應，`failed` 16 只剩 TWSE 3638 2014-09 的 502；其餘 15 檔是 `foreign_exempt` 11、`delisted_notice` 2（3598、3682）、`no_data` 1（TPEx 5371）、`found` 1（1592 英瑞-KY）。副本上 `company-classify --plan` 是 167 檔、27 個請求：3638 與 3697 之後還沒問的 26 檔上市代號；已有存檔回應的 140 檔在 `answered`，不再問。舊程式同一副本是 42 個（多出的 15 檔回應認不得，會再問）。
  - **轉板後又下市**：上櫃 `transferred`、上市 `delisted` 的公司，`transfers` 的輸出列在 `twin_delisted`。上市那段由 `company-backfill` 補，補完再跑一次 `transfers`，上櫃那段才複製得到。
  - **剩下的缺口**：[#786](https://github.com/YiCheng0608/stock-lab/issues/786) 補完後量過，見下一節的[補完後的缺口](#補完後的缺口786)。

## 月營收與季報的下市股缺口（#781）

**缺口**：MOPS 的月營收頁（`t21sc03`）與季報頁（`t163sb04`）每次都用**今天**的上市、上櫃名單重新產生（頁上印的出表日期是查詢當天，舊月份也列著當時還沒上市的公司）。所以兩張表回補到的都只有現存公司：研究 DB 的 `monthly_revenues` 與 `fundamental_snapshots`（`mops_t163sb04`）在 `delisted`、`transferred` 標的上是 **0 列**。2026-11-15 量的時候，日線從 2017-08 起，有日線卻沒有月營收與季報的公司，上市約占 4～6%、上櫃約占 8～11%（2017～2019），2024 年降到 1～2%（[AC-1](https://github.com/YiCheng0608/stock-lab/issues/781#issuecomment-6894356247)）。轉板公司上櫃那段的月營收掛在同一家公司的**上市**標的上，那時上市標的沒有日線，研究工具用不到。條件缺值視為不符合，用到這兩張表的假設選股時會排除之後下市的公司，偏差方向對假設有利（[策略證據](../spec/evidence.md#第一輪x1x8)的加註）。

**目前狀態**（[#786](https://github.com/YiCheng0608/stock-lab/issues/786) 已在研究 DB 補完）
- **季報 EPS**：[#781](https://github.com/YiCheng0608/stock-lab/issues/781) 的工具從 MOPS 的季度 XBRL 整包補（`fundamentals xbrl-fetch`／`xbrl-apply`，[資料來源](../DATA_SOURCES.md#下市股的季度-epsxbrl-整包)）。整包收的是當季全部申報公司，含之後下市的。2013Q1～2024Q3 共 47 季。
- **月營收**：[#782](https://github.com/YiCheng0608/stock-lab/issues/782) 的工具：轉板的舊月份改接到上櫃標的；下市股用 MOPS 單一公司查詢補。
- 用到月營收或季報的已登記假設（S1～S3、X3、X4、X7、H1 歷史樣本外），要等統籌看過[補完後的缺口](#補完後的缺口786)才跑探索段。

**補完後剩下的限制**
- **季報**：
  - 只補 `delisted`／`transferred` 標的；它們要在季底到季底後 670 天內有日線（`quarterly_xbrl.EVIDENCE_WINDOW_DAYS`）。
  - 整包是 2025 年重新打包的，數字是現在的版本：事後更正過的季度，存的是更正後的值（和 `t163sb04` 相同）。
  - 代號重用（見上一節）：清單上 3 段舊公司的最後一根日線都在 2013 年以前（2008-08-25、2008-11-28、2011-11-07），整包從 2013Q1 起，所以寫進這 3 個標的的都是新公司的季報，不必用 `--exclude-file` 重跑。之後清單若加了 2013 年以後才結束的舊公司，以 `--exclude-file`（instrument id 的 JSON 陣列）重跑：
    - 它只擋之後的寫入，輸出的 `excluded_already_written` 是之前已寫進這些標的的列數。
    - 不是 0 時，先停下批次。把列數貼到 Issue，再刪 `fundamental_snapshots` 中 `source = 'mops_tifrs_zip'` 而且 `instrument_id` 在清單裡的列；`raw_payloads` 不動。
- **月營收**：單一公司查詢只查得到下市後仍公開發行的公司。破產或合併消滅、不繼續公開發行的公司（例如 2475 華映、2888 新光金）查不到，這類公司會一直缺值。剩下多少見下面。

### 補完後的缺口（#786）

2026-11-20 在研究 DB 用唯讀連線量。當時日線到 2026-11-13，已補完：

- 季報 EPS：run 8782、8794，共 4,752 列、199 檔。
- 月營收：轉板 run 8783、8862 寫 2,105 列、31 檔；下市股 classify run 8813、backfill run 8814、8861 寫 1,086 列、12 檔。

**分年、分市場**：普通股與 `ipo`，當年有日線的公司數／其中當年沒有任何月營收列的／其中當年沒有任何季報 EPS 列（`period_end` 在當年）的。`dormant` 每個市場只有 1 檔，都不缺，表裡不列。

| 年 | 市場 | active | delisted | transferred |
| --- | --- | --- | --- | --- |
| 2013 | 上市 | 782／8／10 | 69／64／1 | – |
| 2013 | 上櫃 | 566／0／0 | 72／69／3 | 26／4／0 |
| 2014 | 上市 | 800／8／10 | 68／62／2 | – |
| 2014 | 上櫃 | 594／0／0 | 72／70／0 | 25／3／2 |
| 2015 | 上市 | 823／8／10 | 62／56／0 | – |
| 2015 | 上櫃 | 623／0／0 | 74／72／1 | 21／3／1 |
| 2016 | 上市 | 847／8／10 | 61／55／2 | – |
| 2016 | 上櫃 | 652／0／0 | 69／67／2 | 19／2／1 |
| 2017 | 上市 | 867／8／10 | 55／49／2 | – |
| 2017 | 上櫃 | 671／0／0 | 62／60／0 | 19／0／1 |
| 2018 | 上市 | 896／8／10 | 50／44／0 | – |
| 2018 | 上櫃 | 702／0／0 | 55／53／0 | 16／0／0 |
| 2019 | 上市 | 915／8／10 | 41／35／3 | – |
| 2019 | 上櫃 | 721／0／0 | 47／45／2 | 17／0／1 |
| 2020 | 上市 | 927／8／10 | 35／29／1 | – |
| 2020 | 上櫃 | 739／0／0 | 41／39／5 | 13／0／0 |
| 2021 | 上市 | 945／8／10 | 27／21／2 | – |
| 2021 | 上櫃 | 750／0／0 | 31／30／0 | 13／0／2 |
| 2022 | 上市 | 969／8／10 | 20／15／4 | – |
| 2022 | 上櫃 | 777／0／0 | 27／26／1 | 10／0／2 |
| 2023 | 上市 | 997／8／10 | 11／6／0 | – |
| 2023 | 上櫃 | 794／0／0 | 22／21／2 | 7／0／0 |
| 2024 | 上市 | 1,033／8／10 | 9／4／2 | 1／1／0 |
| 2024 | 上櫃 | 824／0／0 | 15／14／2 | 4／0／1 |
| 2025 | 上市 | 1,068／8／10 | 6／2／6 | 1／1／1 |
| 2025 | 上櫃 | 866／0／0 | 9／8／9 | 3／0／3 |
| 2026 | 上市 | 1,098／8／10 | 3／1／3 | 1／1／1 |
| 2026 | 上櫃 | 896／0／0 | 5／5／4 | 2／0／1 |

合計（公司年）：active 23,142／112／140；delisted 1,118／1,022／59；transferred 198／15／17。

**季報 EPS 剩下的缺口**：
- **active**：上市每年缺的 8～10 檔都是存託憑證（`-DR`）。8 檔沒有月營收也沒有季報；泰金寶-DR、晨訊科-DR 有月營收，沒有季報。
- **delisted、transferred**：共 76 個公司年。
  - 34 個：當年的日線沒有跨過任何一個季底，例如 1 月就下市。
  - 26 個：缺的是 2024Q4 以後的季。整包只下載到 2024Q3，2025、2026 年的缺口大多是這個。
  - 16 個：日線跨過 Q1 季底，但 4、5 月就下市，整包裡沒有它們的 Q1：2013 年 3087、4801；2016 年 8053、6286；2017 年 1729；2019 年 2475、3519；2020 年 2499、1333、8287；2022 年 1507、2841、8406、4141；2024 年 2358、2443。推測是下市前沒有申報當季，沒有查證。

**月營收剩下的缺口**：下市股缺的幾乎都是這幾類。「缺的月份」是從 2013-01 或第一根日線的月份起、到最後一根日線的月份，沒有月營收列的月份。

| 類別 | 原因 | 公司 | 缺的月份 |
| --- | --- | --- | --- |
| `not_public` 130 檔 | 不繼續公開發行（破產、合併消滅等），單一公司查詢查不到 | 上市 54 檔、上櫃 76 檔，代號見下 | 2013-01～2026-09，共 9,382 個月 |
| `foreign_exempt` 18 檔 | 最後一個有日線的月份回「外國發行人免申報本項資訊」；`company-classify` 只問那個月，較早的月份沒問（[決定](https://github.com/YiCheng0608/stock-lab/issues/786#issuecomment-7023718411)） | 上櫃 1258、2928、4947、5281、6514、6554、8406、8418；上市 1262、2936、3638、3697、4141、4144、4984、5264、6422、8480 | 每檔是第一根日線（或 2013-01）到最後一根日線的整段，共 1,409 個月 |
| `no_data` 1 檔 | 最後一個月回「查無資料」 | 上櫃 5371 中光電（問的月 2026-08） | 2013-01～2026-08，164 個月 |
| `name_mismatch` 4 檔 | 查詢回的公司名稱和標的名稱不同，不寫 | 上櫃 4712 南璋；上市 2823 中壽、2833 台壽保、2837 萬泰銀 | 共 297 個月：4712 2013-01～2024-02、2823 2013-01～2021-12、2833 2013-01～2015-10、2837 2013-01～2014-09 |
| `delisted_notice` 2 檔 | 回「該 … 上市公司已下市！」 | 上市 3598 奕力、3682 亞太電 | 3598 2013-01～2016-05、3682 2013-08～2023-12，共 166 個月 |

`not_public` 的代號：
- 上市：1469、1507、1701、1704、1715、1724、1729、1902、2311、2315、2325、2358、2361、2437、2448、2456、2475、2499、2841、2847、2856、2888、3061、3080、3315、3383、3454、3474、3514、3519、3536、3559、3561、3573、3579、3584、3599、3698、4725、4733、5259、5280、5305、6131、6145、6172、6251、6286、6289、6702、8008、8078、8427、8497。
- 上櫃：1333、1566、1787、3068、3087、3089、3126、3144、3291、3299、3426、3428、3431、3452、3553、3562、3582、3642、3658、3662、4103、4130、4152、4180、4415、4429、4703、4762、4801、4803、4944、4945、4965、4987、5102、5255、5261、5266、5304、5317、5326、5349、5383、5384、5395、5466、5467、5480、5491、5505、5506、5820、6022、6105、6107、6135、6211、6238、6247、6250、6287、6298、6404、6457、6497、6594、6747、8053、8079、8082、8183、8266、8420、8913、8925、8934。

`found` 12 檔（上櫃 3202、6008、8287；上市 1592、1613、2384、2443、2809、2867、6288、6452、6806）從 2013-01 或第一根日線到最後一根日線都有月營收。1592、6452 上市前的月份回 `foreign_exempt`，不在日線範圍內。

**轉板（`revenue transfers`，run 8862）**：

- **名稱不同而略過，7 個**：轉板前後的公司名稱不同，不認作同一家，不複製。
  - 上櫃那段在 2013 年以後的有 4 檔：1256 F-鮮活→鮮活果汁-KY（缺 2013-01～2016-03）、2636 台驊→台驊控股（2013-01～2016-12）、4912 F-聯德→聯德控股-KY（2013-01～2015-05）、9946 三發→三發地產（2013-01～2013-09），共 125 個月。
  - 上市 6423 億而得-創轉回上櫃的億而得：上市那段 2024-05～2026-01 缺 21 個月。
  - 4104 東貿→佳醫、6230 超眾→尼得科超眾：上櫃那段在 2007～2010 年，早於月營收來源的起點 2013-01，不缺。
- **日線接不上而略過，7 個**：1408、1462、1807、2326、2396、2410、2479。兩段日線相隔 174～658 天；兩段都在 2013 年以前，不缺。
- **`twin_delisted`，15 家**：上櫃 `transferred`、上市 `delisted`。`transfers` 不複製，`company-backfill` 也只補 `found`。
  - 13 家（1107、1408、1462、1807、2326、2341、2381、2396、2410、2479、3053、3080、3142）兩段都在 2013 年以前。只有 3080 威力盟上市那段的 2013-01 缺 1 個月（`not_public`）。
  - 3454 晶睿、4733 上緯：上櫃那段（2007-04-23～2011-07-21、2009-01-15～2010-12-29）早於來源起點。上市那段是 `not_public`，沒有月營收：3454 是 2013-01～2026-03 共 159 個月（日線 2011-07-22～2026-03-18），4733 是 2013-01～2016-08 共 44 個月。這兩家已算在上面 `not_public` 的列裡。

上櫃轉板到上市、上市標的還在交易的 31 檔，上櫃那段的月營收都已複製（2,105 列）。

查詢腳本和輸出在 #786 的回報裡（[#781 AC-1](https://github.com/YiCheng0608/stock-lab/issues/781#issuecomment-6894356247) 的查詢加上 classify、transfers 的分類）。

### 季營收與整包補得到的（#1645）

2026-12-18 在研究 DB 用唯讀連線重量（日線到 2026-11-13），整包從研究 raw（`raw_payloads.source='mops_tifrs'`，2013Q1～2026Q3 共 55 包）在記憶體內讀，0 個請求（[AC-1 回報](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839797989)）。

- **月營收**：依狀態、依年的缺口和上面[補完後的缺口（#786）](#補完後的缺口786)的表逐格相同。依市場合計（含 active），當年有日線、沒有月營收的比例：

  | 年 | 上市 | 上櫃 |
  | --- | --- | --- |
  | 2013 | 72／852（8.5%） | 73／664（11.0%） |
  | 2015 | 64／886（7.2%） | 75／719（10.4%） |
  | 2017 | 57／923（6.2%） | 60／753（8.0%） |
  | 2019 | 43／957（4.5%） | 45／786（5.7%） |
  | 2021 | 29／973（3.0%） | 30／795（3.8%） |
  | 2024 | 13／1,044（1.2%） | 14／844（1.7%） |

  上市每年含 8 檔 `-DR`（active，沒有月營收也沒有季報）。上一節[#781 的「上市約 4～6%、上櫃約 8～11%」](#月營收與季報的下市股缺口781)是日線從 2017-08 起時量的，分母不同。
- **季營收**：`fundamental_snapshots` 在下市、轉板標的上只有整包的 EPS 列（`mops_tifrs_zip`，4,841 列），#1645 量時 `revenue` 全部是空的；已由 #1647 補上（見下面「回補」）。
- **整包補得到的**：「窗口季」是季底起 670 天內有日線的季（同 EPS 回補的規則）。2013～2024 年下市、轉板的窗口季 4,732 個，整包讀得到營收的 4,662 個；有日線而沒有月營收的 1,019 個公司年，983 個至少有一季。讀不到的是整包裡沒有這家（下市前沒有申報當季、部分 KY 公司），TPEx 6497 的 5 季成員裡沒有營收這一行，IFRS 17 的保險（2026 年起）沒有營收。
- **營收的 element**（YTD、沒有維度，比對前綴，不取 `-notes`、`-ar`）。2014Q2、2018Q2、2024Q2 active 每一家都和 `t163sb04` 的營收相同：

  | 格式 | 2013～2017 | 2018 起 |
  | --- | --- | --- |
  | 一般 `ci` | `tifrs-bsci-ci:OperatingRevenue` | `ifrs-full:Revenue` |
  | 其他 `mim` | `ifrs:Revenue` | `ifrs-full:Revenue` |
  | 證券 `bd` | `tifrs-bsci-bd:TotalRevenue` | `ifrs-full:Revenue` |
  | 銀行 `basi` | `tifrs-bsci-basi:NetIncome`（淨收益） | 同左 |
  | 金控 `fh` | `tifrs-bsci-fh:NetIncomeLoss`（淨收益） | 同左 |
  | 保險 `ins`（舊格式） | `tifrs-bsci-ins:OperatingRevenue` | 同左；2026Q1 起沒有 |

- **季營收不能當月營收用**：單季（Q2～Q4 用同年前一季 YTD 相減）和同季三個月的月營收加總比，active 一般業 4 季（2014Q2、2018Q4、2021Q3、2024Q2）差 ≤ 3 千元的 44～67%、差 1% 以內合計 88～95%，差超過 1% 的 5～13%。所以整包只補季頻率的營收，不拆成月、不補進 `monthly_revenues`。
- **回補**（[#1647](https://github.com/YiCheng0608/stock-lab/issues/1647)，`fundamentals xbrl-revenue`，[規則](../DATA_SOURCES.md#下市股的季度-epsxbrl-整包)）：2026-12-19 寫入研究 DB（run 90224，2013Q1～2026Q3，台北 14:15～14:58；冪等重跑 run 90225 `updated 0`；日線到 2026-11-13）。0 個請求。
  - **補完後**：`mops_tifrs_zip` 4,841 列中 `revenue` 有值 **4,832**（delisted 4,096／4,105、transferred 736／736），和 `--dry-run` 相同。各年：2013 657、2014 641、2015 612、2016 565、2017 510、2018 444、2019 374、2020 311、2021 249、2022 178、2023 136、2024 87、2025 57、2026 11。
  - **留空 9 列**：TPEx 6497 的 7 季（2015Q4、2016Q1、2017Q1、2018Q1～Q4）成員裡沒有營收這一行；2867 的 2026Q1、Q2 是 IFRS 17，沒有營收。值 ≤ 0 的 16 列是申報值（6131 2018～2020 的 `ifrs-full:Revenue` 是負數；4712、6497、8082 有申報 0），照存，active 的 `t163sb04` 也有 102 列 ≤ 0。
  - **和上面 4,662 的差**：2013～2024 補了 4,764 列。上面的 4,662 是依「那一年有日線」算的窗口季；本命令填所有空著的 `mops_tifrs_zip` 列。其中 104 列的公司在該季所屬年份沒有日線（例如 Q4 的列，公司隔年才有日線），4,771 − 104 = 4,667 就是上面已有 EPS 的家季數。
  - **核對**：55 季和 `t163sb04` 的營收相同 90,988、不同 0、比不到 5（6026 不在 2013Q2、2013Q4、2014Q2 的整包；1519 2021Q2、6243 2023Q3 的成員讀不了）。2026Q2 只比到 1 家：研究 DB 的 `t163sb04` 那季只有 1 列，其他公司是快照來源；相鄰的 2026Q1（相同 1,977）、2026Q3（相同 444）不同都是 0，所以照寫（這季寫 2 列，[決定 7862082811](https://github.com/YiCheng0608/stock-lab/issues/1647#issuecomment-7862082811)）。
  - **現在沒有工具讀這一欄**：研究工具沒有共用的載入會讀 `fundamental_snapshots.revenue`。`evidence_lib._load_quarters` 只讀 EPS；第十五、十六輪的工具讀的是 `data_json` 裡 `t163sb04` 的欄，下市列的 `data_json` 沒有那些欄。之後要用季營收的假設，要讀 `revenue` 欄才會含下市、轉板股；共用載入由用到它的那一輪的工具單加。
  - **回退**（只清這次填的，用 `revenue_element` 認列；不要在 `xbrl-apply` 或本命令跑的時候執行）：`UPDATE fundamental_snapshots SET revenue = NULL, data_json = json_remove(sl_json(data_json), '$.revenue_element', '$.revenue_context') WHERE source = 'mops_tifrs_zip' AND json_extract(sl_json(data_json), '$.revenue_element') IS NOT NULL;`（用註冊 `sl_json` 的連線跑，見[讀壓縮 JSON 欄的 SQL](#讀壓縮-json-欄的-sql)）

**第五十六輪的四個 NOA 科目**：目前沒有假設要用，不回補；之後要用時照 [#1645 提問 7839886506](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839886506) 的草案開單。整包都有（季底 instant、沒有維度；帶 `Others` 與連字號的是明細，不取）：

| 科目 | 2013～2017 | 2018 起 | 一般業有值的比例（2014Q2／2018Q2／2024Q2） |
| --- | --- | --- | --- |
| 其他流動資產 | `OtherCurrentAssets`（一般、證券、其他） | 同左 | 94.7%／95.4%／89.8% |
| 無形資產 | `IntangibleAssets`（一般、證券、保險）；`IntangibleAssetsNet`（銀行、金控、其他） | `IntangibleAssetsAndGoodwill`（全部格式） | 82.8%／83.2%／86.6% |
| 其他流動負債 | `OtherCurrentLiabilities`（一般、證券、其他） | 同左 | 98.8%／99.3%／98.6% |
| 其他負債 | 一般、證券：其他非流動負債 `OtherNoncurrentLiabilities`；銀行、金控、保險、其他：`OtherLiabilities` | 同左 | 91.2%／89.7%／85.2% |

- 銀行、金控、保險不分流動，沒有流動兩科。缺的是成員裡沒有這一科，留空、不補零。下市、轉板股的窗口季比例相近（一般業 2013～2017：92.3%、84.1%、98.5%、89.9%）。
- **還沒查的兩點**：2013～2017 的 `IntangibleAssets` 含不含商譽（2018 起的名稱含商譽）；銀行的無形資產在下市、轉板的窗口季只讀到 2013～2017 18／38、2018 起 0／30，可能用別的名稱。

### 轉板標的的銜接（#1645）

2026-12-18 研究 DB 唯讀量（[AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839843653)）：

- **配對**：`transferred` 106 個（上櫃 93、上市 13），每一個在另一交易所恰好有 1 個同代號標的；`delisted` 標的在另一交易所有同代號的 15 個，全是這些的對方（`twin_delisted`），沒有漏標的轉板。
- **相接**：99 對舊標的最後一根和新標的第一根之間沒有其他交易日；新標的第一天開盤 ÷ 舊標的最後收盤中位數 +1.6%、最大 6.9%，沒有超過漲跌幅限制的。2013 年以後的有 36 對。名稱不同的 8 對（4104→佳醫、6230→尼得科超眾、9946→三發地產、4912→聯德控股-KY、4927→泰鼎-KY、1256→鮮活果汁-KY、2636→台驊控股、6423 億而得-創→億而得）是更名或改成控股公司，也都相接。
- **不相接**：7 對，都是 2009 年以前上市轉上櫃（1408、1462、1807、2326、2410、2479、2396），中間隔 114～444 個交易日，價格不連續。
- **代號重用**：106 對裡 0 對。
- **兩邊的財報重複**：同一段的月營收與季報在兩個標的上都有：舊標的有 #782 的複製與整包 EPS，新標的在第一根日線之前有今天公司頁列出的那幾年。
- **研究工具預設不接**：各標的的日線各算，所以新標的前 19 個交易日不在 `evidence_lib.universe` 的母體（要 20 根算均量），日線回看重新起算；`trade_research` 以「轉板」出場。載入時接起來的選項（預設關）見[研究工具的轉板銜接](#研究工具的轉板銜接1648)。

## 重大訊息（`events`）的已知缺口（#1274）

研究 DB 的 `events`（`source=mops_material_information`，MOPS `t05st02` 的日期查詢）有三類漏掉的列和一段缺口（缺口已由 #1276 補上，見下）。2026-12-05 重讀已存的 raw、唯讀量測，0 個請求（[#1274 回報 7431611315](https://github.com/YiCheng0608/stock-lab/issues/1274#issuecomment-7431611315)）；處理方式見[決定 7431656546](https://github.com/YiCheng0608/stock-lab/issues/1274#issuecomment-7431656546)。

**漏掉的列**（2004-02-01～2024-09-27，依「代號＋發言日期落在標的的日線範圍、不分交易所」對到的標的計數；同期現有約 96.8 萬則）：

| 類別 | 原因 | 則數 |
| --- | --- | ---: |
| 下市股的 `pub` 列 | `t05st02` 每列的 `marketKind` 是**查詢當天**的市場別，已下市公司的舊公告標 `pub`；`worker.mops_events.parse_event_list` 只收 `sii`／`otc` | 83,418（275 檔） |
| collect 沒寫的 `sii`／`otc` 列 | 2012-05～2024-09-27 的事件由 #702 的 collect 寫，傳給 `pipeline._upsert_event` 的是當天名單上的標的；少數仍標 `sii` 的下市股（例如 3598、3682）這段沒寫。2004-02～2012-04 由 `events backfill` 寫，用 DB 全部標的，收得到 | 946 |
| 轉板股的舊段 | 標的照「今天的市場別＋代號」找（`_write_event`），上櫃轉上市的公司上櫃那幾年的公告寫在上市標的（日期早於它的日線），上櫃標的那段沒有事件；另有標 `pub` 的 1,938 則 | 11,545 |

- 所以研究 DB 裡有重大訊息的下市股，2004～2013 年每年只有 2～9 檔（16 檔列標 `sii`、由 `events backfill` 寫入的），2014 年起 0 檔。這是研究工具的存活者偏差，不是來源少了資料：raw 裡下市股的公告都在。
- `rotc` 列（興櫃）研究 DB 沒有標的，不收；代號重用的舊段照[日線排除清單](#研究工具的日線排除清單)不收。

**缺口**：

- **`events` 的 2024-09-28～2026-08-02（已補）**：原本研究 volume 沒有這 674 個日曆日的 `t05st02` raw，`events` 這段只有 08-03 清單帶進來的 2026-08-02 的 2 則（#1274 估計應有上市、上櫃約 12～15 萬則）。2026-12-05 13:09～15:08 由 [#1276](https://github.com/YiCheng0608/stock-lab/issues/1276) 以現有的 `events backfill`（每天 1 個請求、間隔 3 秒，`events` 一起寫）分 6 次補完：`python -B -m worker.cli events backfill --start-date <起> --end-date <迄>`，每次 112～113 天（2024-09-28～2025-01-18、～2025-05-11、～2025-08-31、～2025-12-21、～2026-04-12、～2026-08-02），run 61963～61968 都是 `success`，674 個請求，每次約 14 分鐘（`stock-lab-backend:v1.2.100`）。
  - 唯讀讀回：674 天都有 raw（50.6 MB），`event_coverage_states` 都是 `verified`；這段的 `events` 共 143,499 則（上市 87,608、上櫃 55,891），在估計之內。
  - **受影響的段**：補的 2024-09-30～2026-08-02 落在策略證據的已用段（2024-09-30～2026-11-13，[分段](../spec/evidence.md#分段)）。下面「影響範圍」的四個假設是補之前跑的，結果不重跑（狀態紀錄的限制段）。
  - 缺口裡有日線、之後下市的 22 檔，查詢時已標 `pub`，這次沒有收；#1277 的重讀（第二次執行）收了其中 21 檔（下市 17、轉板 4）。另一檔 6514（下市，最後一根日線 2024-10-08）在缺口裡的 raw 沒有公告，沒有可收的列。第二次執行的 `pub` 18 檔是這 17 檔加上 `dormant` 的 1589（見[下市與轉板股的重大訊息重讀](#下市與轉板股的重大訊息重讀1277)）。
- **週末、休市日與 2026-11-14 以後（已補）**：2012-05 起週六、週日與休市日沒查過，2026-11-14 以後研究 DB 沒有 collect，共 1,318 個日曆日沒有核實（2026-12-08 量）。2026-12-08 由 [#1365](https://github.com/YiCheng0608/stock-lab/issues/1365) 以 `events backfill --only-missing` 補完（2012-04-01～2026-12-07，1,318 個請求），做法與讀回見[週末與 2026-11-14 以後的重大訊息](#週末與-2026-11-14-以後的重大訊息1365)。
- **`market_summaries` 的 2024-09-28～2026-11-02** 沒有列。研究工具不讀這張表，不處理。

**影響範圍**：讀 `events` 重大訊息的研究工具只有 `explore_research.load_context`（`ctx.announcements`），用到它的已登記假設是 X8、AB2（`round20_research`）、AD1（`round21_research.announced`）、AE1（`round22_research`，經 AD1 的 `announced`）；A1 的「和 X8 的重疊」、AE1 的「和 AD1 的重疊」只列出，跟著變。
- 四個都是「沒有通過（探索段）」，限制與輸入的變化量寫在[策略證據的狀態紀錄](../spec/evidence.md#狀態紀錄)。
- `events` 的缺口只落在已用段，這四個都沒有跑到。
- `exit_research` 只讀 `event_type=suspension`，不受影響。

**處理**：

1. [#1276](https://github.com/YiCheng0608/stock-lab/issues/1276)：用現有的 `events backfill` 補缺口的 raw 與事件，674 個請求，分 6 次（已完成，見上面「缺口」）。#1273 的董事會決議回補已含這段（見[股利與減資的董事會決議](#股利與減資的董事會決議1273)）。
2. [#1277](https://github.com/YiCheng0608/stock-lab/issues/1277)：用研究 DB 專用、0 個請求的重讀命令收上面三類列，重用 #1273 的 raw 走訪與對標的。轉板股已寫在新交易所標的上的列保留不動，另寫一份到舊交易所的標的。正式 DB 的 daily 與 `worker.mops_events` 的行為不改。已完成（2026-12-05），見下一節。

**#1277 已完成（2026-12-05）**：三類漏列已寫進研究 DB 的 `events`（2004-02-01～2026-11-13），讀 `events` 的新假設可以登記。已登記的 X8、AB2、AD1、AE1 照狀態紀錄的限制段不重跑；AB2 以新代號重新登記，在下一輪登記單處理（[#1274 決定](https://github.com/YiCheng0608/stock-lab/issues/1274#issuecomment-7431656546)第 6 點）。

### 下市與轉板股的重大訊息重讀（#1277）

上面三類漏掉的列，由 `worker.cli events reread` 從已存的 `t05st02` raw 寫進 `events`，**0 個請求**（[#1277](https://github.com/YiCheng0608/stock-lab/issues/1277)）。

**命令**：[`worker.events_reread`](../../backend/worker/events_reread.py)，`events reread --start-date <查詢日> --end-date <查詢日> [--reapply] [--fallback-raw-dir /prod/raw]`。

- **讀 raw、manifest、整天失敗**：和[股利與減資的董事會決議](#股利與減資的董事會決議1273)用同一套（[`worker.t05st02_raw`](../../backend/worker/t05st02_raw.py)）：同一個查詢日的每一份 raw 合成一份清單，本 volume 沒有的檔從 `--fallback-raw-dir` 讀；每個查詢日一列 `ingestion_runs`（`run_type=events_reread_day`、`request_key=events_reread:<YYYY-MM-DD>`），一天一個 commit，中斷後重跑就是續跑；raw 不可信的那天記 `failed`、不寫，整體 `partial`、exit 2。
- **對標的**：代號相同、`stock`／`ipo`、發言日期落在標的第一根到最後一根日線之間，不分交易所；**不放寬天數**（董事會決議放寬 7 天，這裡不放寬，和 #1274 的量測相同）。`rotc`（含對得到標的的 `rotc_matched`）、對不到（`unmatched`）、兩個標的都在範圍內（`ambiguous`）、落在[日線排除清單](#研究工具的日線排除清單) `code_reuse` 範圍的列只計數、不寫。
- **寫入**：照 collect 的 `pipeline._write_event`（同一則公告以發言時間＋主旨認），同一天同主旨的多則照 collect 的規則加「（發言時間 …）」。標的已經有同一則公告（同日、同發言時間、同主旨）的列**不動**（`present`），所以重跑不寫任何列。轉板股寫在新交易所標的上的列保留，另寫一份到舊交易所的標的（[決定 7431656546](https://github.com/YiCheng0608/stock-lab/issues/1274#issuecomment-7431656546) 第 2 點）。寫入的列 `details_json.reread` 是 `events_reread_v1`，`raw_payload_id` 是那天第一份有它的 raw。不寫 `news_items`、不改日期的覆蓋紀錄（`event_coverage_states` 只看 `sii`／`otc`）。
- **原因**（`by_reason`）：`pub`（`marketKind` 是 `pub`）、`other_board`（標 `sii`／`otc`，對到另一個交易所的標的：轉板股的舊段）、`same_board`（標 `sii`／`otc`、同交易所，collect 沒寫的）。`by_reason_status` 再依標的的 `status` 分（例如 `pub/delisted`、`pub/transferred`）。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json` 就拒絕（`refused`、exit 2），不開 session、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。正式 DB 的 daily、`events backfill` 與 `worker.mops_events` 不變，`pub` 列照舊不收。

**輸出**：一個 JSON。`list_rows` 是清單列（晚上的公告在當天與隔天的清單各一列），其餘計數的單位都是**公告**（清單的鍵：代號、發言日期、發言時間、序號）：前一個查詢日在同一次執行裡讀過時，隔天清單裡它已有的列只計 `repeated`，不再進其他計數。中斷後續跑時，續跑第一天的前一晚公告（前一天是 `done_before`）會再算一次，所以兩次執行的計數相加會多出這幾則；要對照的數用一次跑完的輸出。

- `requests`（永遠 0）、`days`／`success`／`failed`／`done_before`／`empty_days`、`days_without_capture` 與 `longest_gaps`。
- 寫入：`inserted`（新寫的公告）、`present`（標的已有的公告，不動）、`refreshed`（標的有同主旨、沒有發言時間的舊列，交給 `_write_event`：有說明全文的快照列保留，其餘改寫它的 `details_json`、`raw_payload_id`、`collected_at`；不是 0 時回報要說明）。
- 不寫：`rotc`（其中 `rotc_matched` 是代號＋日期對得到標的的，例如曾上市、上櫃後轉興櫃的公司；#1274 量到 2024-09-27 為 0）、`other_market`、`unmatched`、`ambiguous`、`code_reuse`。
- `repeated`（上面說的隔天重複）、`duplicate_rows`（同一天清單裡發言時間、主旨都相同的公告，照 collect 併成一列）。
- `by_reason`／`instruments_by_reason`／`by_reason_status`、`by_year`（發言日期的年 × 原因的公告數與檔數）、`inserted_with_twin`（新寫的公告裡，同代號另一個標的也有同一則的筆數）、`captures_read`、`missing_captures`、`duration_seconds`。檔數（`instruments_by_reason`、`by_year` 的 `instruments`）是集合大小，兩次執行不能相加。
- 每個查詢日的同一組計數也記在那天 `ingestion_runs.metadata_json`（`run_type=events_reread_day`），不含檔數。進度每月一行 JSON 寫在 stderr。

**重複計到的工具**：同一則公告在新、舊交易所標的各一列時，`explore_research.load_context` 讀進 `ctx.announcements` 的是兩列。新交易所標的那一列的日期早於它的日線，不在那天的母體裡，所以訊號、名單、AD1 的去年同季 `ann_date` 都不受影響；只有覆蓋統計會算兩次：X8 的 `coverage.announcements`（依年的符合主旨則數）、AB2 `--coverage-only` 的 `news_by_year` 列數、AD1 依季的財報公告則數，以及 AD1／AE1 報告的「重大訊息 N 則」。

**跑法**（2026-12-05 已照這樣跑完，結果見下面「實測」）：分兩次執行，第一次正好是 #1274 量測的期間（2004-02-01～2024-09-27），它的輸出直接對照 #1274（AC-3）；第二次跑缺口補完之後的 2024-09-28～2026-11-13。第二次的第一天（2024-09-28）會再算一次 09-27 晚上的公告（見上面「輸出」）。

```bash
# IMG＝含 #1277 的 backend image；研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑。不改 schema，不必先跑 init-db
# 第一次：到 2024-09-27
docker run -d --name research-1277-events-1 --network none \
  -v stock-lab-research:/data -v stock-lab_stock-data:/prod:ro -e STOCK_DATA_DIR=/data "$IMG" \
  sh -c 'python -B -m worker.cli events reread --start-date 2004-02-01 --end-date 2024-09-27 --fallback-raw-dir /prod/raw > /data/logs/events-reread-1.json 2> /data/logs/events-reread-1.err; echo $? > /data/logs/events-reread-1.exit'
# 第一次結束（exit 0）後，第二次：2024-09-28～2026-11-13
docker run -d --name research-1277-events-2 --network none \
  -v stock-lab-research:/data -v stock-lab_stock-data:/prod:ro -e STOCK_DATA_DIR=/data "$IMG" \
  sh -c 'python -B -m worker.cli events reread --start-date 2024-09-28 --end-date 2026-11-13 --fallback-raw-dir /prod/raw > /data/logs/events-reread-2.json 2> /data/logs/events-reread-2.err; echo $? > /data/logs/events-reread-2.exit'
```

**實測**（2026-12-05，`stock-lab-backend:v1.2.102`，0 個請求，[#1277 回報 7435931500](https://github.com/YiCheng0608/stock-lab/issues/1277#issuecomment-7435931500)）：

| | 第一次（2004-02-01～2024-09-27） | 第二次（2024-09-28～2026-11-13） |
| --- | ---: | ---: |
| 查詢日（全部 `success`） | 6,260 | 777 |
| raw（研究 volume／`/prod`） | 8,421／0 | 674／104 |
| `inserted` | 97,168 | 1,393 |
| `present` | 853,750 | 158,532 |
| `refreshed`、`rotc_matched`、`ambiguous` | 0 | 0 |
| 不寫：`rotc`／`unmatched`／`code_reuse` | 31,375／203,652／1,835 | 14,780／9,412／0 |
| `inserted_with_twin` | 11,545 | 223 |
| 耗時／記憶體峰值（`--memory 2g`） | 354 秒／98 MiB | 56 秒／84 MiB |

- **寫入合計 98,561 則**：`pub` 85,847 則（293 檔；`delisted` 83,806、`transferred` 1,938、`dormant` 103，`dormant` 都是 1589 永冠-KY）、轉板股舊段 11,768 則（91 檔）、collect 沒寫 946 則（4 檔）。研究 DB 的 `events`（`mops_material_information`）從 1,132,292 則變成 1,230,853 則。既有列一列都沒改（`refreshed` 0）。2024-09-28～2026-11-13（第二次執行）寫了 `pub` 1,170 則（18 檔，含 1589）、轉板股舊段 223 則（4 檔），#1274 說的缺口裡之後下市或轉板的公司就在這段。
- **和 #1274 對照**（2004-02-01～2024-09-27，逐則比對 `missing_rows.pkl`）：
  - 轉板股舊段 11,545、轉板股 `pub` 1,938、collect 沒寫 946 三類完全相同。
  - 下市 `pub` 82,735 比 #1274 的 83,418 少 683 則（−0.82%）。少的全是 4415：#1274 自己的代號重用判斷到 2011-11-07 為止，這段之後到日線排除清單 `code_reuse` 範圍結束的列，它算進了下市 `pub`，這裡照排除清單不寫。
  - 這裡寫了、#1274 沒有的列：0。
- **同一則公告在兩個標的各一列**：11,768 筆，全是轉板股舊段。會重複計到它們的工具見上面「重複計到的工具」。
- **已登記假設的輸入**：X8、AB2、AD1、AE1 用 #1274 的量法重量（只量輸入），各項和 #1274 的推估相同（[狀態紀錄](../spec/evidence.md#狀態紀錄)的限制段不改）。

### 週末與 2026-11-14 以後的重大訊息（#1365）

2012-05 起研究 DB 的 `t05st02` 只在 collect 跑的交易日查，週六、週日與休市日沒查過；2026-11-14 以後研究 DB 沒有 collect。週末白天的公告因此不在 `events`，董事會決議與經理人異動也就沒有這些日子的列（「週末的公告」，見[股利與減資的董事會決議](#股利與減資的董事會決議1273)、[經理人異動](#經理人異動1324)）。[#1365](https://github.com/YiCheng0608/stock-lab/issues/1365) 用 `events backfill --only-missing` 只查還沒核實的日子補上（選項見 [CLI](CLI.md)）。

- **怎麼判「核實」**：用 `event_coverage_states`，和 collect 的缺日補查同一個判法。`verified`、`empty` 跳過；`partial`（查過但失敗）、`unqueried`（沒有紀錄，或只有快照的 `unsupported`）要查。
- **406「查無相符資料」**：當天和前一晚都沒公告時，MOPS 回 `code=406 message='查無相符資料'`，不回空表。判法不變，照舊記 `partial`：2024-08-01～08-06 交易日也回過 406，研究 DB 那幾天 0 則事件，是來源異常（[決定 7503596218](https://github.com/YiCheng0608/stock-lab/issues/1365#issuecomment-7503596218)）。`worker.board_decisions` 讀同一份 raw 時把 406 當空清單。
  - `--only-missing` 時，406 不算進「連續 5 天失敗就停」（不加也不歸零；要訊息完全是「查無相符資料」，406 配其他訊息照舊算失敗）；但週一到週五連續 5 天回 406（中間的週末不打斷，有回答的日子會打斷）照樣停。
  - 這些日子列在輸出與 run metadata 的 `no_data_dates`，`no_data_counts` 分週末、平日計數。它們仍是 `partial`，之後再跑 `--only-missing` 會再查一次（每天 1 個請求）。
  - 2004-02～2012-04 逐日查過的 861 個週末日裡，verified 630、empty 136、partial 95；研究 DB 的 partial 日全是 406。
- **要查多少**（2026-12-08 唯讀量測，2012-04-01～2026-12-07，0 個請求，[回報 7503547178](https://github.com/YiCheng0608/stock-lab/issues/1365#issuecomment-7503547178)）：5,364 個日曆日，已核實 4,046，要查 1,318 天：週六 639、週日 651、平日 28。
  - 平日的 28 天：休市沒人查的 3 天（2012-05-01、2018-12-31、2019-01-01）；春節休市回 406 的 5 天（2013-02-13、2014-02-03、2015-02-19、02-20、2016-02-11）；交易日回 406 的 4 天（2024-08-01、02、05、06）；2026-11-16～12-07 研究 DB 沒有 collect 的 16 天。
  - 2025 年與 2024-09-28～2026-08-02 由 #1276 每天都查過，0 天。
  - 估計 1,318 個請求、11 批（`--dry-run` 切的，每批最多 120 天），照 #1276 的實測（約 7.4 秒／天）約 2.7 小時。

**跑法**（統籌在 PR 合併、master CI 綠後跑；不改 schema，不必先跑 `init-db`）：

```bash
# IMG＝含 #1365 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑。END＝最後一個完整的日子（台北昨天）
# 0. 核對要查的日數與分批（0 個請求、不寫 DB、不持有維護模式）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli events backfill \
  --start-date 2012-04-01 --end-date "$END" --only-missing --dry-run > /tmp/plan-1365.json
# 1. 照 batches 依序補（每天 1 個請求、間隔 3 秒）；某批 aborted 或 failed 就停，看 err 再決定
BATCHES='2012-05-01:2013-06-23 …'   # 換成第 0 步 batches 的 start:end，空白分隔
docker run -d --name research-1365-events "${R[@]}" -e BATCHES="$BATCHES" "$IMG" sh -c '
  n=0; for b in $BATCHES; do n=$((n+1))
    python -B -m worker.cli events backfill --start-date "${b%%:*}" --end-date "${b##*:}" --only-missing \
      > /data/logs/events-1365-$n.json 2> /data/logs/events-1365-$n.err
    grep -q "\"aborted\": null" /data/logs/events-1365-$n.json && ! grep -q "\"status\": \"failed\"" /data/logs/events-1365-$n.json || { echo "$n" > /data/logs/events-1365.exit; exit 1; }
  done; echo 0 > /data/logs/events-1365.exit'
# 2. 收下市與轉板股的列（#1277，0 個請求）：新查的日子沒有 manifest，不必 --reapply
docker run -d --name research-1365-reread --network none "${R[@]}" -v stock-lab_stock-data:/prod:ro "$IMG" \
  sh -c 'python -B -m worker.cli events reread --start-date 2012-05-01 --end-date "'"$END"'" --fallback-raw-dir /prod/raw > /data/logs/events-reread-1365.json 2> /data/logs/events-reread-1365.err; echo $? > /data/logs/events-reread-1365.exit'
# 3. 董事會決議（新的查詢日沒有 manifest，不必 --reapply；406 的日子在這裡是空清單、success）
docker run -d --name research-1365-decisions --network none "${R[@]}" -v stock-lab_stock-data:/prod:ro "$IMG" \
  sh -c 'python -B -m worker.cli decisions backfill --start 2012-05-01 --end "'"$END"'" --fallback-raw-dir /prod/raw > /data/logs/decisions-1365.json 2> /data/logs/decisions-1365.err; echo $? > /data/logs/decisions-1365.exit'
# 4. 經理人異動（整張表一個版本，不加 --start／--end；表裡只有 v2，--reapply 不改舊列，加不加結果相同）
docker run -d --name research-1365-management --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli management-changes backfill --reapply > /data/logs/management-changes-1365.json 2> /data/logs/management-changes-1365.err; echo $? > /data/logs/management-changes-1365.exit'
```

- **預期**：第 1 步 1,318 個請求左右（`END` 晚於 2026-12-07 時多出那幾天），每批 `aborted` 是 null；補的日子是 `verified`、`empty`，或列在 `no_data_dates` 的 406 `partial`。每批 `no_data_counts.weekend` 占該批查詢日的比例明顯高於 2004～2012 的約 11%（95／861）時，停下來查來源（MOPS 若對所有請求都回 406，平日防呆在 28 個平日裡幾乎不會觸發）。第 2～4 步 0 個請求，`events`、`corporate_decisions`、`management_changes` 只增不減（`management_changes` 的 `removed` 0）。
- **讀回**（2026-12-08 實跑，統籌讀回 [7515548700](https://github.com/YiCheng0608/stock-lab/issues/1365#issuecomment-7515548700)；查詢都用 `mode=ro`＋`query_only`，證據在 `stock-lab-data/evidence/1365/`）：
  - **請求數與耗時**：第 1 步（2012-04-01～2026-12-07，11 批）1,318 個請求（查詢日 120 × 10 批＋118），台北 15:06～18:33，每批約 19 分鐘；每批 `aborted` 都是 null，`status` 7 批 `success`、4 批 `partial`，`partial` 全部是 406。第 2～4 步都是 0 個請求、exit 0，三步合計約 3 分鐘（`decisions backfill` 31.6 秒）。
  - **補的日子**：1,318 天裡 verified 1,222、empty 56、406 `partial` 40；406 以外的 `partial` 0 天。
    - 406 的 40 天依星期：一 1、三 1、四 2、五 1、六 4、日 31。週末 35 天占週末查詢日的 2.7%（35／1,290），低於 2004～2012 的約 11%。
    - 平日還是 406 的 5 天都是春節休市（2013-02-13、2014-02-03、2015-02-19、2015-02-20、2016-02-11），**沒有交易日**；2024-08-01、02、05、06 這次都查到了。
  - **新增的 `events`**（`mops_material_information`，依 `event_date` 年；括號是其中週末日的則數）：2012 1,983（205）、2013 3,145（341）、2014 3,066（338）、2015 2,924（349）、2016 3,918（642）、2017 4,240（909）、2018 4,258（843）、2019 4,772（1,096）、2020 4,557（1,017）、2021 5,301（1,119）、2022 4,934（798）、2023 4,576（1,121）、2024 5,690（685）、2026 2,791（49），2025 年 0（#1276 已查過）。
    - 合計 56,155 列；第 1 步每批的 `events_written` 合計 57,127，含已存在、`collected_at` 沒變的列。
    - 第 2 步 `events reread` 新增 682 列（`delisted` 608、`transferred` 63、`dormant` 11）。跑完 `events` 合計 1,243,872 則。
  - **`corporate_decisions`**（`board_decision_v1`）：46,806 → 46,979，新增 173 列、更新 14 列、刪 0。依公告年新增（括號是週末日公告）：2012 2（2）、2013 15（15）、2014 19（19）、2015 15（15）、2016 14（14）、2017 15（15）、2018 19（19）、2019 15（15）、2020 11（11）、2021 11（11）、2022 6（6）、2023 17（17）、2024 8（7）、2026 6（0）。2013～2023 每年 6～19 則，和[週末的公告](../DATA_SOURCES.md#股利與減資的董事會決議)寫的每年約 1～16 則同級。
  - **`management_changes`**（`management_change_v2`，`--reapply`）：51,710 → 52,138，新增 428 列，`removed` 0。依公告年新增（括號是週末日公告）：2012 15（15）、2013 24（24）、2014 19（19）、2015 19（19）、2016 23（23）、2017 14（14）、2018 18（18）、2019 43（42）、2020 30（30）、2021 21（21）、2022 12（12）、2023 32（32）、2024 76（13）、2026 82（1）。2024 與 2026 的平日列來自 2024-08 那 4 個交易日與 2026-11-16 以後的 16 天。

### 公開收購的主旨（#1295）

「公開收購的目標公司」（第三十四輪提問時的 AU2，併購套利）重提前的準備。[#1295](https://github.com/YiCheng0608/stock-lab/issues/1295) 在 2026-12-06 讀研究 DB，唯讀，只讀主旨、日期、標的狀態與筆數，**沒有讀或算任何報酬、價格或價差**。結論是**不重提**（[決定 7443810166](https://github.com/YiCheng0608/stock-lab/issues/1295#issuecomment-7443810166)）。

**主旨規則（v3，定稿）**：
- 讀法同[第三十四輪 AU1](../spec/evidence.md#第三十四輪au1) 第 1 點：
  - `source='mops_material_information'`、`event_type='material_information'`、`instrument_id` 非 NULL；
  - 含 #1277 的列；
  - 轉板股的雙列不去重。
- 主旨先去掉所有空白（含換行），再套下面五條：
  1. 含「公開收購」；
  2. 含「收購本公司」「對本公司」「收購本行」「對本行」「接獲」其中之一（目標公司自己的公告）；
  3. 不以「代」開頭、不含「本公司代」（代子公司公告）；
  4. 不含「買回」「庫藏」（公司以公開收購買回自己的股份）；
  5. 不含「更正」「補充」「取消」「撤銷」「終止」「停止」「失敗」「未成就」「不成就」。
- 同一檔在 [d − 365 日曆日, d) 內有別的符合列就不算第一次。延長、條件成就、審議結果這類後續公告，靠這條去掉。

**抽樣**（照 [X8 主旨抽樣](../spec/evidence.md#第一輪x1x8)的前例）：
- 抽法：依 `sha256("<發言日期>:<instrument_id>:<主旨原文>")` 排序，取前 50 則，逐則判是不是「目標公司自己發的、關於別人公開收購本公司股份的公告」。

| 版 | 和前一版的差別 | 符合則數 | 前 50 則的準確度 |
| --- | --- | ---: | --- |
| v1（提問的初版） | 第 2 條只有「收購本公司」「對本公司」，第 3 條只有「不以代開頭」 | 643 | 50／50 |
| v2 | 第 2 條加「收購本行」「對本行」「接獲」 | 733 | 50／50 |
| v3 | 第 3 條加「不含『本公司代』」 | 730 | 50／50 |

- **v1 → v2**：2019-11 起，目標公司的第一則公告多半是標準格式「本公司接獲X申報及公告之公開收購申報書、公開收購說明書及相關書件等有關收購通知之訊息說明」，v1 收不到。
  - v2 讓 21 件收購的事件日提早 4～14 天，都在 2020 年以後；另多出 3 件。
  - 多收的 90 則逐則看過，除了下一點的 3 則都是目標公司的公告。
- **v2 → v3**：瑞傳（6105）的「本公司代重要子公司瑞祺電通股份有限公司公告：…」是母公司代發的，目標是瑞祺電通。
- **第 3～5 條排掉的**：v3 排掉 69 則，幾乎都是更正、補充與代子公司公告。
  - 同一檔 [d − 365, d] 內沒有符合列的只有 1 則：永崴投控（3712）2026-08-26 代子公司森崴能源公告。目標是子公司，排掉是對的。
  - 所以排除詞沒有排掉任何目標公司的第一則公告。
- 抽到的主旨原文與逐則判定在 [AC-2 回報 7443754548](https://github.com/YiCheng0608/stock-lab/issues/1295#issuecomment-7443754548)。

**依年則數**（v3；含「公開收購」的 1,605 則都對到標的；`events` 到 2026-11-13）：

| 年 | 含「公開收購」 | 符合主旨 | 被 365 日規則去掉 | 留下 |
| --- | ---: | ---: | ---: | ---: |
| 2004 | 1 | 0 | 0 | 0 |
| 2005 | 7 | 3 | 1 | 2 |
| 2006 | 22 | 8 | 2 | 6 |
| 2007 | 64 | 31 | 20 | 11 |
| 2008 | 21 | 18 | 16 | 2 |
| 2009 | 53 | 12 | 7 | 5 |
| 2010 | 55 | 20 | 15 | 5 |
| 2011 | 20 | 11 | 8 | 3 |
| 2012 | 70 | 32 | 24 | 8 |
| 2013 | 92 | 63 | 47 | 16 |
| 2014 | 61 | 39 | 31 | 8 |
| 2015 | 91 | 35 | 23 | 12 |
| 2016 | 64 | 29 | 24 | 5 |
| 2017 | 103 | 45 | 29 | 16 |
| 2018 | 113 | 62 | 44 | 18 |
| 2019 | 81 | 48 | 38 | 10 |
| 2020 | 118 | 58 | 41 | 17 |
| 2021 | 106 | 47 | 36 | 11 |
| 2022 | 78 | 30 | 22 | 8 |
| 2023 | 40 | 16 | 12 | 4 |
| 2024 | 77 | 34 | 22 | 12 |
| 2025 | 156 | 50 | 37 | 13 |
| 2026（到 11-13） | 112 | 39 | 30 | 9 |
| 合計 | 1,605 | 730 | 529 | 201 |

**樣本，所以不重提**：
- **探索段**（訊號日 2007-12-28～2019-12-30）：
  - 事件（同一檔同一個 T）88 件，T 在共同口徑母體（`evidence_lib.universe(panel, T, 1000)`）內的 27 件。
  - 有成交的事件日 17 天（T+1 有日線、可交易、不是漲停鎖死，照 `round33_research` 的判法）。
- **驗證段**：不讀日線，只讀 `events`。過了 365 日規則的列，不同的發言日期是 46 天，這是有成交事件日的上限。
- 兩段都不到 60，照 K1、AR2 的規則一定記「無法判定」。
- 能讓樣本變多的改法都是看樣本調參數，不做：放寬母體、拉長 365 日規則、改用 T 日。
- 之後要重提，先回應樣本數。
- 探索段買得到的 17 檔，持有 60 個交易日內下市或轉板的是 0 檔：之後下市的 9 檔，最後一根日線都在 T+60 之後。

**和已登記假設的關係**（只依定義；v3 符合的 730 則）：

| 假設 | 同一則也符合對方的主旨規則 | 是不是同一機制 |
| --- | ---: | --- |
| AD1、AE1（`round21_research.announced` 的財報主旨） | 0 | 不是：它們是財報公告的時點與之後的漂移，這裡是第三方以固定的收購價收購 |
| X8（`explore_research.is_buyback`） | 0 | 不是：X8 是公司自己以市價買回，這裡的買方是別人、價格是事先公告的收購價（#1288 決定 7437008633 第 2 點） |
| AR2（`corporate_decisions` 的 `capital_reduction_cash`） | 0（同一檔、同一天、同主旨） | 不是：減資按面額退還 |
| AU1（`no_news_20`，不分主旨） | 不適用 | 不是：這裡的事件股在 T 有消息，依定義不在 AU1 那幾天的名單 |

## 回補怎麼跑

長工作一律用 `docker run -d` 的獨立容器跑，日誌寫在研究 volume 的 `/data/logs/`，不靠 session 的背景 shell：統籌或工程師換手、背景 shell 被收掉，都不會中斷它。每一段都可以中斷後重跑：`backfill` 從各段的 manifest 接續，已完成的日期不再請求；其他命令重跑冪等。

- **daily 時段**（#1838）：台北 21:15～23:30 不起跑；當晚的 daily 成功後[提早放行](COORDINATOR_REFERENCE.md#daily-時段的放行)。容器是 `--network none`，要自己看得到正式的 daily 日誌才會放行，所以在放行期間起跑的研究工具加這兩個參數（`logs` 子目錄、唯讀；不要改成掛整個正式 volume）：

  ```text
  --mount type=volume,src=stock-lab_stock-data,dst=/daily-logs,volume-subpath=logs,readonly -e STOCK_RUN_MINUTES=<估計分鐘>
  ```

  沒加就照舊禁到 23:30。`STOCK_RUN_MINUTES` 只在 21:30 那輪成功到 22:50 之間才需要，現在加估計超過 22:50 就拒跑；會自己停的 `backtest_research.py`、`audit.py`、`raw_compress.py` 不用帶。不經這些工具的腳本，在 `docker run` 前先跑 `python3.12 tools/ops/daily_gate.py check --minutes <估計分鐘> &&`。對外抓資料的命令不受影響，照下一點的時段。
- **間隔**：`backfill`、`corporate-actions sync`、`trading-halts`、`revenue backfill`、`fundamentals backfill`、`events backfill`、`index-bars backfill`／`futures-history` 這些命令，對每個官方 host 至少間隔 3 秒（`worker.cli.BACKFILL_HOST_INTERVAL_SECONDS`）；daily 與它的 catchup 仍用各 host 自己的間隔。`revenue company-classify`／`company-backfill` 用自己的 5 秒（`monthly_revenue_company.INTERVAL_SECONDS`，#782）。
- **時段**：台北 21:15～23:30 不送請求（正式 daily 在跑）。日行情用 [`tools/research/history_backfill.py`](../../tools/research/history_backfill.py) 逐月跑：由新到舊，一個月一次 `backfill`（約 10 分鐘）；每個月開始前，台北時間落在 21:00～23:30 時，先等到 23:30。進度與每個月的結束碼記在 `/data/logs/history-backfill.jsonl`，重跑時跳過已完成的月份。其他命令都是幾分鐘到一小時，在 21:00 之前開始。
- **耗時**：副本實測每個交易日約 15～26 秒（2026-11-14，3 秒間隔；上市 3 個、上櫃 3 個請求，加上每批 1 個 MOPS 清單，2008 年以前每月多 1 個 `MI_5MINS_HIST`）：2012-04-25～05-08 九個交易日 152 秒、2004-02-11～02-20 八個交易日 153 秒、2014-11-24～12-05 十個交易日 258 秒。這些是短副本上的數字。[#715](https://github.com/YiCheng0608/stock-lab/issues/715) 之前，每個 collect 收尾都把 DB 裡全部的 Event 重新投影成新聞（每筆約 0.23 ms），所以每天會再多一段隨回補長度變長的時間：批 1 從 2024-09 的每天約 28 秒長到 2023-12 的 47 秒。修正後 collect 只投影自己寫入的 Event，收尾約 1 秒，不再隨歷史變長；新聞頁的清單（[#1978](https://github.com/YiCheng0608/stock-lab/issues/1978)）每次更新都讀全部新聞，所以 `history_backfill.py` 帶 `--skip-news-list` 不更新（同一天的重放，Event 2.3 萬／8.7 萬／17.5 萬筆時：改前 6.5／17.2／34.8 秒，改後 0.7／0.4／0.9 秒）。所以每個交易日約等於 collect 本身的 16～18 秒，加上約 1 秒的簿記。批 3～5 約 3,900 個平日，估計約 20 小時的請求時間，再加上每晚 21:00～23:30 的暫停。回補容器要用含 #715 修正的 image 才會變快。
- **每月的啟動段**：從程序開始到這個月的 backfill run 建立。[#722](https://github.com/YiCheng0608/stock-lab/issues/722) 之前，每個月的 `backfill` 都跑一次 `init_db`，即使 DB 已經在 head，也會對整個 DB 跑兩次 `PRAGMA integrity_check`。這段跟著 DB 大小變長：批 1 從 2024-09 的 80 秒長到 2023-07 的 147 秒；DB 到 4.8 GB 時，容器在 `--memory 3g` 下快取裝不下整個 DB，變成 360～470 秒。修正後，DB 已經在 head 就跳過 `init_db`（`app.db.ensure_schema`，daily 從 #150 起也是同一條規則），啟動段約 1～2 秒，不隨歷史變長。在 4.8 GB 的副本上重放同一天兩次：改前 320、398 秒，改後 1.3、1.5 秒。所以每個月只剩各交易日的時間。DB 落後 head 時，第一個月照舊跑完整的 migration 與整庫檢查。回補不再每月檢查整庫，改由 `history_backfill.py` 在每批結束時自動跑一次 `PRAGMA integrity_check` 與 `foreign_key_check`；最後一個月失敗了也照跑。結果寫成 `history-backfill.jsonl` 的一列 `integrity`（各自的結果與秒數），不是 `ok` 或有外鍵違反就以 exit 3 結束。4.8 GB 的 DB 在 `--memory 3g` 下約 6～7 分鐘。#702 的驗收表引用這一列。
- **`init-db` 只在研究 DB 落後 head 時跑**：研究 DB 已在 head（`alembic_version` 等於程式的最後一個 revision）時不跑，各節跑法裡的 `init-db` 那一行跳過。`init_db` 不管有沒有待跑的 revision，都對整庫跑兩次 `PRAGMA integrity_check`（[`backend/app/db.py`](../../backend/app/db.py) `ensure_schema` 的 docstring），研究 DB 約 2 小時（主檔 26 GB，[#1330 回報](https://github.com/YiCheng0608/stock-lab/issues/1330#issuecomment-7493421005)）。
- **讀回時有 `-wal` 就用 `mode=ro`**：回補容器結束後，研究 DB 旁可能留著沒有 checkpoint 的 `-wal`。這時以 `immutable=1` 開會讀錯（`database disk image is malformed`，或漏掉 WAL 裡的列），改用 `mode=ro`（#1330 讀回時留著 6 MB 的 `-wal`，同一則回報）。[讀研究 DB 的入口](#讀研究-db-的入口)照這條規則開。
- **舊版面**：實測過的三段（2004-02、2007-04、2012-04～05、2014-11～12）找出三個舊版面，已處理（[各來源最早可得](../DATA_SOURCES.md#各來源最早可得)）：2009 年以前 `MI_INDEX` 沒有指數表、T86 較舊版面的外資欄（2012-05 實測，改版日未確認）、TPEx 法人 2014-12 起的 16 欄版面。版面在實測日之間的其他改版沒有逐一確認，例如 TPEx 法人改成 24 欄的那天：parser 認不得的版面，可能讓那天法人欄是空值而沒有 warning（T86），或記核心 warning 讓那天變 `partial`（TPEx），所以每一批讀回時都要查各欄非空的比例（回補執行單的驗收）。
  - `MI_INDEX` 價格指數表的加權指數列名，2019-04-29 是「加權股價指數」，已存 raw 的其他日子都是「發行量加權股價指數」。兩個名稱都接受，完全比對（`sources.TWSE_INDEX_NAMES`，[#764](https://github.com/YiCheng0608/stock-lab/issues/764)）。研究 volume 已存的 2019-04-01～2024-09-27 有價格指數表的 1,340 天裡，只有這一天是舊名稱。名稱不在清單裡時，那天會因為找不到 TAIEX 列而整天失敗，錯誤是 `did not contain one finite positive price-index TAIEX row`。這時要看 raw 的列名，再決定要不要加進清單。

### 建研究 DB

由正式 DB 的唯讀副本開始（[取正式 DB 的唯讀副本](LOCAL.md#取正式-db-的唯讀副本)），複製進研究 volume；新建的 volume 是 root 擁有，先 chown 給容器使用者 1000：

```bash
# 換值：D＝副本目錄；IMG＝含 #692 的 backend image（正式在跑的 tag 或任務 image）
docker volume create stock-lab-research
MSYS_NO_PATHCONV=1 docker run --rm --network none -u 0 -v stock-lab-research:/data -v "$D":/src:ro "$IMG" \
  sh -c 'cp /src/stock.db /data/stock.db && mkdir -p /data/raw /data/locks /data/logs \
    && printf "{\"purpose\": \"research_history\", \"issue\": 692}\n" > /data/research-db.json \
    && chown -R 1000:1000 /data'
```

**研究標記 `research-db.json`**：容器裡研究 volume 與正式 volume 都是 `/data/stock.db`，路徑分不出來，所以建研究 DB 時在 `stock.db` 旁邊寫這個檔（內容的 `purpose` 是 `research_history`）。`history_backfill.py` 要它存在、而且有設 `STOCK_SESSION_BASIS_START` 才起跑，否則印 `refused`、exit 2。正式 volume 永遠不放這個檔。

**種子列的 raw 檔在正式 volume**：上面只複製 `stock.db`、`raw/` 是空的，所以研究 DB 從正式 DB 帶來的 `raw_payloads` 列（`collected_at` 早於建立研究 DB 的時間），檔案只在正式 volume `stock-lab_stock-data`，研究 volume 沒有副本。2026-11-15 有 11,780 列，檔案在正式 volume 都完整（[#772 回報](https://github.com/YiCheng0608/stock-lab/issues/772#issuecomment-6892968517)），統籌決定不補複製（[6893166947](https://github.com/YiCheng0608/stock-lab/issues/772#issuecomment-6893166947)）。稽核研究 DB 的 raw 時，這些列要對正式 volume 判讀：[`tools/audit/raw_files.py`](../../tools/audit/raw_files.py) 加上 `--fallback-raw-dir`，例如 `-v stock-lab-research:/data:ro -v stock-lab_stock-data:/prod:ro … --db /data/stock.db --fallback-raw-dir /prod/raw`，在正式 volume 完整的列記在 `whole_in_fallback`，不列為壞檔。

### 跑一批

```bash
# 共同的參數；換值：IMG 同上
R=(-v stock-lab-research:/data -e STOCK_DATA_DIR=/data \
   -e STOCK_SESSION_BASIS_START=2004-02-11 -e STOCK_INDEX_HISTORY_START=2004-02-01 \
   -e STOCK_HISTORY_CREATE_UNMATCHED=1)
# 日行情與籌碼，例如批 1（2019-01-02～2024-09-27）
MSYS_NO_PATHCONV=1 docker run -d --name research-bars-1 "${R[@]}" "$IMG" \
  sh -c 'python -B tools/research/history_backfill.py --from 2019-01-02 --to 2024-09-27 > /data/logs/bars-1.json 2> /data/logs/bars-1.err'
# 進度
MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" tail -n 3 /data/logs/history-backfill.jsonl
```

其他命令接在同樣的 `docker run -d … "${R[@]}" "$IMG" sh -c 'python -B -m worker.cli <命令> > /data/logs/<名稱>.json 2>&1'` 後面：

| 資料 | 命令 | 備註 |
| --- | --- | --- |
| 除權息 | `corporate-actions sync --start-date 2004-01-01 --end-date 2024-09-30 --apply` | 每月 TWSE、TPEx 各 1 個請求，含權的列另查明細；TWT49U 的起日自動夾到 2003-05-05。民國 99 年（2010）以前 TWT49U 的資料日期寫成兩位數民國年（`93年02月11日`），[#818](https://github.com/YiCheng0608/stock-lab/issues/818) 起才讀得懂；之前的 image 在第一個月就以 `TWSE TWT49U row without a code or date` 失敗，要用含 #818 的 image 跑。早於 2005-01-25 的含權列沒有明細，要用含 [#821](https://github.com/YiCheng0608/stock-lab/issues/821) 的 image：之前的 image 會跳過這些列、run 以 `partial` 結束；#821 起寫成欄位空白、以參考價還原的列（輸出的 `reference_factor_rows`，見上面的[已知限制](#下市與轉板的標的)）。2009 年以前有員工紅利轉增資的除權列要用含 [#891](https://github.com/YiCheng0608/stock-lab/issues/891) 的 image，之前的 image 會把三欄寫成 null（同一節）。上櫃 2007-11 以前 `exDailyQ` 沒有列 |
| 指數日 K | `index-bars backfill --from-month 2004-02 --to-month 2007-12`，之後每 48 個月一段 | 一次最多 48 個月（`MAX_MONTHS`） |
| 月營收 | `revenue backfill --months 60 --end-month 2018-08`、`--end-month 2023-08`，再 `--months 8 --end-month 2013-08` | 從 2013-01 起（#692 D4） |
| 季報 | `fundamentals backfill --quarters 20 --end-quarter 2017Q4`，再 `--quarters 20 --end-quarter 2022Q4` | 從 2013Q1 起 |
| 季報（下市、轉板股） | `fundamentals xbrl-apply --start 2013Q1 --end 2024Q3 --dir /xbrl`（整包目錄唯讀掛到 `/xbrl`，由 `fundamentals xbrl-fetch` 在 09:00～20:30 下載；Git Bash 要 `MSYS_NO_PATHCONV=1`，否則 `/xbrl` 被改寫成 Windows 路徑） | **每一批建了新的下市標的之後都跑一次**：已寫的列 `unchanged`，只寫新標的；先和 `t163sb04` 核對，不同就停（#781）。約 1 小時，照上面以 `docker run -d` 跑、日誌寫 `/data/logs/`；沒有 `research-db.json` 時拒絕，批次持有維護模式時 exit 75。**跑完接著跑 `fundamentals xbrl-revenue --start 2013Q1 --end <季> --dir /xbrl`**：新寫的列營收是空的，這個命令只填空欄（[#1647](https://github.com/YiCheng0608/stock-lab/issues/1647)，見[季營收與整包補得到的](#季營收與整包補得到的1645)）；`xbrl-apply` 重跑會沿用已填的營收 |
| 季報可得日：外國發行人的 Q2（#1101） | 先不加 `--apply` 跑一次 `fundamentals foreign-deadlines`，貼各認法的家數與 `groups`，再加 `--apply` 跑 | 只跑一次（之後的 `fundamentals backfill`、`xbrl-apply` 已照新規則寫）；0 個請求，幾秒內完成。研究 volume 同時只有一個 writer，開跑前看 `docker ps`。2026-11-27 唯讀試算：2021Q2～2026Q2 共 694 列，其中 `name_suffix` 5 列（4803、6404、8427） |
| 季度資產負債表、現金流量表 | 先 `fundamentals statements-check-fetch --start 2013Q1 --end <季> --dir /xbrl`（每季一頁 `t163sb05`，09:00～20:30），再 `fundamentals statements-apply --start 2013Q1 --end <季> --dir /xbrl`（整包目錄同上一列） | 寫 `quarterly_statements`（[欄位與規則](../DATA_SOURCES.md#整包的資產負債表與現金流量表)，#1083）。每季先和 `t163sb04`、`t163sb05` 核對，不同就停；重跑 `changed 0`。和上一列一樣，每一批建了新的下市標的之後再跑一次。**短期投資、有息負債與淨利的 17 欄**（0050，#1140；[欄名與實測](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：研究 DB 已補（2026-12-03，run 61961，2013Q1～2026Q3）。DB 升到 0050 後，已寫的列這 17 欄是 NULL，用同一個命令重讀 `fundamentals statements-apply --start 2013Q1 --end 2026Q3 --dir /xbrl` 補上：0 個請求，`--dry-run` 50 分鐘、正式 52 分鐘（`v1.2.94`），照上面以 `docker run -d` 跑。每一列都是 `updated`（`data_json.elements` 多了新欄，`collected_at` 也更新），原 15 欄的值不變：跑前先把 15 欄匯出、跑後逐列比對（這次 99,325 列 0 異）。讀這張表 `data_json` 或 `collected_at` 的研究輪有驗證段還沒跑時先不重讀（這次核對到第二十八輪，沒有要等的，[7363694565](https://github.com/YiCheng0608/stock-lab/issues/1140#issuecomment-7363694565)）。**研發、營業費用分項、折舊與攤銷的 7 欄**（0056，#1257；[欄名、規則與實測](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：研究 DB 已補（2026-12-04，run 61962，2013Q1～2026Q3）。DB 升到 0056 後，已寫的列這 7 欄是 NULL，同樣用 `fundamentals statements-apply --start 2013Q1 --end 2026Q3 --dir /xbrl` 重讀補上：0 個請求，`init-db` 0054→0056 1 小時 37 分、正式 50 分鐘（`v1.2.99`），照上面以 `docker run -d` 跑。每一列都是 `updated`，原 32 欄的值不變：跑前先把 32 欄匯出、跑後逐列比對（這次 99,325 列 0 異）。寫入前多核對營業費用合計對 `t163sb04`「營業費用」。讀這張表 `data_json` 或 `collected_at` 的研究輪有驗證段還沒跑時先不重讀（這次核對到第三十一輪，沒有要等的，[7410617448](https://github.com/YiCheng0608/stock-lab/issues/1257#issuecomment-7410617448)）。**營運資金逐科的 4 欄**（0066，#1381；[欄名與各格式的名稱](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：研究 DB 已補（2026-12-09，run 81337，2013Q1～2026Q3；[讀回 7525154198](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7525154198)、[冪等 7527042468](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7527042468)）。DB 升到 0066 後（和 0065 同一次 `init-db` 最省），已寫的列這 4 欄是 NULL，同樣用 `fundamentals statements-apply --start 2013Q1 --end 2026Q3 --dir /xbrl` 重讀補上：0 個請求，正式台北 00:12～01:21 約 70 分鐘（同時間正式 DB 在跑 #1357 的 `corporate-actions rebuild`，[7523050566](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7523050566)），冪等重跑 run 81338 約 68 分鐘、`changed 0`，照上面以 `docker run -d` 跑。這次 `updated 99,015`、`unchanged 310`、`inserted 0`，`unreadable 3` 和預期相同（2014Q1、2021Q2、2023Q3 各 1 份）。有任一科的列與銀行、金控、保險的列是 `updated`（`elements` 或 `not_applicable` 變了），4 科都沒申報的一般、證券、其他格式的列 `data_json` 不變、是 `unchanged`；原 39 欄的值不變：跑前先匯出、跑後逐列比對（以 `id` 對列），比的是舊 39 欄、`announcement_date`、`source`、`data_as_of`，以及 `data_json` 去掉 `elements` 與 `not_applicable` 裡 4 個新鍵後的其餘全部（`instrument_id`、`period_end`、`fiscal_period` 也比；`raw_payload_id`、`collected_at` 隨值變、不比）；另核 4 個新欄有值的列 `elements` 一定有那一鍵、反之亦然（比對腳本全文見 [#1381 回報 7510530719](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7510530719)；這次 99,325 列 0 異）。磁碟：`data_json` 目前 99,325 列共 245 MB（平均 2.5 KB），每列最多多 4 個 element 約 300 bytes，DB 增量估 50 MB 以內；一季一個 commit，WAL 平常是那一季改到的頁（幾十 MB），有別的讀者擋住 checkpoint 時最多長到整張表改過的頁（估 0.4 GB）。讀這張表 `data_json` 或 `collected_at` 的研究輪有驗證段還沒跑時先不重讀（開單時核對到第三十九輪，沒有要等的：讀這張表的 AF2、AG2、AH1、AQ2 都是探索段沒通過；起跑前再核一次，這次沒有要等的，[7523050566](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7523050566)）。**合約負債與預收款項的 3 欄**（0073，[#1456](https://github.com/YiCheng0608/stock-lab/issues/1456)；[欄名、各格式的名稱與 2018Q1 的改變](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：研究 DB 已補（2026-12-11，run 89493，2013Q1～2026Q3，和 0074 的 2 欄同一次重讀；[回報 7613189476](https://github.com/YiCheng0608/stock-lab/issues/1456#issuecomment-7613189476)）。程式要含 `CurrentAdvances`（[決定 7607304563](https://github.com/YiCheng0608/stock-lab/issues/1456#issuecomment-7607304563)：2018Q1 起一般、證券、其他格式的預收款項是 `ifrs-full:CurrentAdvances`，0073 第一版的程式沒讀，只讀到保險；PR #1494 補上，image 從 master `e349ae4c` build）。這次正式台北 12:14～13:27 約 73 分鐘，`updated 99,313`、`unchanged 12`、`inserted 0`，`unreadable 3` 和預期相同（2014Q1、2021Q2、2023Q3 各 1 份），`advance_receipts names disagree` 0；冪等重跑 run 89494 約 76 分鐘、`changed 0`；跑前匯出、跑後逐列比對 99,325 列 0 異（0073、0074 的 5 欄一起不比）。DB 升到 0073 後（只 `ADD COLUMN`，不重寫表；和同一批別單的 migration 同一次 `init-db` 最省），已寫的列這 3 欄是 NULL，同樣用 `fundamentals statements-apply --start 2013Q1 --end 2026Q3 --dir /xbrl` 重讀補上：0 個請求，預估約 70 分鐘（同 #1381；開 PR 前在暫存 DB 試跑 2016Q4、2017Q4、2018Q1、2023Q4 共 4 季 4 分鐘），照上面以 `docker run -d` 跑。有任一科的列與銀行、金控的列是 `updated`，3 科都沒申報的列是 `unchanged`（第一版程式試跑那 4 季 7,388 列 `updated` 3,546；加了 `CurrentAdvances` 之後 2018 年起報預收款項、沒報合約負債的列也是 `updated`）。原有欄位不變：跑前先匯出、跑後逐列比對（以 `id` 對列），比的是 0073 之前的全部欄（`raw_payload_id`、`collected_at` 隨值變、不比）與 `data_json` 去掉 `elements` 與 `not_applicable` 裡 3 個新鍵後的其餘全部；另核 3 個新欄有值的列 `elements` 一定有那一鍵、反之亦然（比對腳本同 #1381，`NEW` 換成這 3 欄，全文見 #1456 的回報）。磁碟：每列最多多 3 個 element（各約 70 bytes），銀行、金控的列只多 `not_applicable` 的 3 個名稱，DB 增量估 30 MB 以內；WAL 同 #1381（平常幾十 MB，有別的讀者擋住 checkpoint 時估 0.4 GB）。讀這張表 `data_json` 或 `collected_at` 的研究輪有驗證段還沒跑時先不重讀（開單時核對到第四十三輪，沒有要等的：讀這張表的 AF2、AG2、AH1、AQ2、AV1、AV2 都是探索段沒通過；起跑前再核一次）。**不動產持有的 2 欄**（0074，[#1463](https://github.com/YiCheng0608/stock-lab/issues/1463)；[欄名、各格式的名稱與只讀 IASB taxonomy 的理由](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：研究 DB 已補（2026-12-11，和 0073 的 3 欄同一次重讀 run 89493、冪等 run 89494 `changed 0`，計數與比對見上一段；讀回見 #1463）。DB 升到 0074 後（只 `ADD COLUMN`，不重寫表；和 0069～0073 同一次 `init-db` 最省），已寫的列這 2 欄是 NULL，同樣用 `fundamentals statements-apply --start 2013Q1 --end 2026Q3 --dir /xbrl` 重讀補上：0 個請求，預估約 70 分鐘（同 #1381；開 PR 前在暫存 DB 試跑 2013Q4、2016Q4、2019Q2、2023Q4 共 4 季），照上面以 `docker run -d` 跑。#1456 的研究 DB 重讀還沒跑時，同一次重讀會一起寫 0073 的 3 欄與本次的 2 欄，跑一次就好。幾乎每列都有 PPE，所以幾乎每列都是 `updated`；兩科都沒申報的列是 `unchanged`，`not_applicable` 不變。原有欄位不變：跑前先匯出、跑後逐列比對（以 `id` 對列），比的是 0074 之前的全部欄（`raw_payload_id`、`collected_at` 隨值變、不比）與 `data_json` 去掉 `elements` 裡 2 個新鍵後的其餘全部；和 #1456 併成一次跑時，0073 的 3 欄與它們的 `elements`、`not_applicable` 鍵也不比。另核新欄有值的列 `elements` 一定有那一鍵、反之亦然（比對腳本同 #1456，`NEW` 換成這次不比的欄，全文見 #1463 的 PR）。磁碟：每列最多多 2 個 element（各約 50 bytes）與 2 個數，約 10 萬列，DB 增量估 20 MB 以內；WAL 同 #1381（平常幾十 MB，有別的讀者擋住 checkpoint 時估 0.4 GB）。讀這張表 `data_json` 或 `collected_at` 的研究輪有驗證段還沒跑時先不重讀（開單時核對到第四十五輪，沒有要等的：讀這張表的 AF2、AG2、AH1、AQ2、AV1、AV2 照 #1456 的核對都是探索段沒通過，第三十九～四十五輪沒有讀這張表的登記；起跑前再核一次） |
| 轉投資、赴大陸投資與文字段（Q4） | `fundamentals xbrl-notes-apply --start 2013Q4 --end 2025Q4 --only-q4 --dir /xbrl`（整包目錄同上兩列，13 季的整包都已在） | 寫 `xbrl_investees`、`xbrl_mainland_investees`、`xbrl_text_blocks`（0075，[#1466](https://github.com/YiCheng0608/stock-lab/issues/1466)；[欄位與規則](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）。0 個請求；寫給誰同 `statements-apply`，不做彙總頁核對；重跑 `changed 0`，和上兩列一樣，每一批建了新的下市標的之後再跑一次。**研究 DB 已回補**（2026-12-12，run 89495，2013Q4～2025Q4；[回報 7634422407](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7634422407)，各季實數見 [DATA_SOURCES](../DATA_SOURCES.md#整包的資產負債表與現金流量表)）：`init-db` 0074→0077 39 分（DB 16.5 GB，峰值 87 MiB）；回補 33 分（XML 季 49～61 秒、inline 季 188～241 秒，峰值 531 MiB，記憶體上限 2 GB）；冪等重跑 run 89496 26 分、`changed 0`（峰值 377 MiB）。照上面以 `docker run -d` 跑，三步各一個容器。磁碟：DB 增量 212 MB（約 202 MiB，`dbstat` 三張表含索引：`xbrl_investees` 79 MB、`xbrl_mainland_investees` 37 MB、`xbrl_text_blocks` 96 MB）；一季一個 commit，跑完 WAL 45 MB。讀回：`SELECT period_end, COUNT(DISTINCT instrument_id), COUNT(*) FROM xbrl_investees GROUP BY 1`；`SELECT period_end, row_kind, COUNT(*) FROM xbrl_mainland_investees GROUP BY 1, 2`；`SELECT period_end, element, SUM(present), COUNT(*) FROM xbrl_text_blocks GROUP BY 1, 2`；每季的整包家數、讀不了的成員與對照檔沒有的地點代碼看該 run 的 `coverage_manifest`。 |
| 減資停止買賣 | `trading-halts --start 2011-01-01 --end 2024-09-30` | 起日夾到各來源的起始日（TWSE 2011、TPEx 2013），輸出 `not_published_before`。恢復日在 2015-04-16 以前的 89 列 TWSE 資料，最後交易日要用已存的日線推（[DATA_SOURCES](../DATA_SOURCES.md#減資停止買賣)，#776）：日線還沒補到的月份會拒絕（`no bar before the resumption`），所以要等那段日線補完再跑：批 4 後跑一次（2012-05～2015-04，含批 3 的 2015 年），批 5 後再跑一次（2011-01～2012-04）。推不出的列記在 `conflicts`（不是 `rejected`），每列記 warning `TWSE trading halts rejected: …`，run 是 `partial`。批 4 之後應看到 TWSE `inferred_from_bars` 65、`updated` 3（2408、2438、3536：日期不變，只有 `details_json` 多了晚列的 `same_resumption_rows`，2408 的 `last_trade_date_basis` 改成 `inferred_from_bars`）、`conflicts` 22（恢復日 2011-01～2012-01，`no bar before the resumption`）、`rejected` 0、`removed` 0，其他列 `unchanged`（2026-11-16 在批 4 後的副本實測，PR #789）。批 5 之後，那 22 列由 `conflicts` 轉成寫入 |
| 面額變更停止買賣（#1349） | `trading-halts --start 2019-01-01 --end 2026-12-07 --reason par_value_change` | 只問面額變更的兩張表（TWSE `TWTB8U`、TPEx `pvChgRslt`），減資的列不動；見下面的[面額變更停止買賣](#面額變更停止買賣1349) |
| 休市表 | `trading-calendar --year 2021 --year 2022` | 2020 年以前沒有內容 |
| 注意股票與處置股票 | `trading-notices backfill` | 見下面的[注意股票與處置股票](#注意股票與處置股票1090) |
| 週末交易日（#790） | 三步，照順序跑：<br>1. `python -B tools/research/history_backfill.py --from 2004-02-11 --to 2018-12-31 --weekend-sessions`（用 `history_backfill.py` 的那行 `docker run -d`，不是 `worker.cli`）<br>2. 含週末交易日的每個月，各跑一次 `index-bars backfill --from-month <月> --to-month <月>`<br>3. `indicators --rebuild` | 補月份模式沒送的星期六、星期日（`OFFICIAL_WEEKEND_SESSIONS`，[DATA_SOURCES](../DATA_SOURCES.md#交易日的判定與週末交易日)）。<br>**為什麼要另跑**：已完成的月份，request key 是 success，不會再送；所以每個週末交易日各跑一個單日 backfill。progress 檔記 `weekend` 行，和 `month` 行分開，暫停與最後的整庫檢查和月份模式相同。<br>**第 2 步**：單日 backfill 從 `MI_INDEX` 寫 TAIEX 收盤；重跑 `index-bars` 後，那天的 `no_close_row` 會變成 `upgraded`。`index-bars` 不讀已存 raw，每月重發 4 個請求。<br>**請求數**：單日 backfill 每天約 11 個：上市 6（含 3 個名冊 OpenAPI）、上櫃 4、MOPS 1，是 2026-11-16 在副本上補 2012-12-22 的實測數；2012-05 以前沒有 T86，2009 年以前多 1 個 `MI_5MINS_HIST`。`index-bars` 每月 4 個。總數約為「天數 × 11 ＋ 月數 × 4」，清單的 23 天分在 22 個月，約 253 ＋ 88 ＝ 341 個請求。<br>**耗時**：副本上每天約 3.5 分鐘（這次為了不和批 5 疊加，請求間隔拉到 30 秒；照預設 3 秒會更短），加上最後一次整庫檢查約 14 分鐘（13.5 GB 的副本） |
| 上櫃舊版 `0.00` 價格的修正（#819） | 兩步：SQL 刪除＋`no-trade-days --start 2007-04-23 --end 2011-11-11`，命令全文見下節[上櫃舊版 0.00 價格的修正](#上櫃舊版-000-價格的修正819) | 只跑一次，跑完後才跑 `indicators --rebuild` |
| 股價淨值比與發行股數（#1075） | `valuation backfill --start 2004-02-11 --end <日線截止日> --feed twse-pb --feed twse-shares --feed tpex-pb --feed tpex-shares --fallback-raw-dir /prod/raw`，另以 `-v stock-lab_stock-data:/prod:ro` 唯讀掛正式 volume | 見下節[股價淨值比與發行股數](#股價淨值比與發行股數1075)：一個程序跑完，已成功的日子不再請求；每個 host 間隔 3.5 秒，台北 21:15～23:30 等待；要先跑 `init-db` 到 0041（只檢查所選 feed 的表，#1134）。四個 `--feed` 要寫明：不加 `--feed` 是七個 feed，會多送 `tpex-foreign` 與 `tpex50-daily` 的請求，DB 也要到 0049 |
| 外資持股（#1121） | `valuation backfill --start 2004-02-11 --end <日線截止日> --feed twse-foreign --feed tpex-foreign` | 見下節[外資持股](#外資持股1121)：上市 0 個請求（讀 `twse-shares` 已存的 raw，要先有那個 feed），上櫃每個交易日 1 個；`init-db` 到程式 head |
| 內部人持股、設質與轉讓申報（#1133） | `insider backfill --start 2002-01 --end <最新一期的月> --feed irb110 --feed irb130 --feed t56sb21` | 見下節[內部人持股、設質與轉讓申報](#內部人持股設質與轉讓申報1133)：三個 feed 一個程序，已成功的月不再請求；每個 host 間隔 3.5 秒，台北 21:15～23:30 與偶數整點前後 10 分鐘等待；要先跑 `init-db` 到 0048 |
| 董監持股不足法定成數（#1330） | `insider backfill --start 2003-08 --end <最新一期的月> --feed irb100 --feed irb210` | 見[董監持股不足法定成數](#董監持股不足法定成數1330)：同上一列的命令與規則，寫 `director_shortfall_monthly`；要先跑 `init-db` 到 0062（不帶 `--feed` 時五個 feed 都跑，研究 DB 還沒到 0062 會拒絕） |
| 富櫃50 每日成分股（#1134） | `valuation backfill --start 2010-04-30 --end <日線截止日> --feed tpex50-daily` | 見[富櫃50 每日成分股](#富櫃50-每日成分股1134)：每個上櫃交易日 1 個請求，其餘規則同 #1075 那一列；要先跑 `init-db` 到 0049。只檢查所選 feed 的表，研究 DB 還沒到 0049 時 #1075、#1121 那兩列照跑 |

回補日線或除權息之後，對研究 DB 跑 `indicators --rebuild`（研究工具自己算報酬，不讀指標；要用 API 或回測時才需要）。

### 上櫃舊版 0.00 價格的修正（#819）

2007-04-23～2011-11-11 的上櫃 `dailyQuotes` 在沒有一般交易時，四個價格都填 `0.00`（[DATA_SOURCES](../DATA_SOURCES.md#官方無成交日)）。#819 之前的 parser 把這種列寫成收盤價 0 的日線，研究 DB 有 14,121 根：234 檔，全部是 `source='tpex'`，各年 2007 年 1,351、2008 年 4,980、2009 年 3,158、2010 年 1,973、2011 年 2,659。正式 DB 從 2023-09 起，沒有這種列。

用含 #819 的 image 重跑 `backfill --force` 修不好，原因有兩個：

- collect 只 upsert 本次解析出的列，不刪已存的列。在副本上實測 2011-11-01，以 `overwrite=True` 寫入後，16 根照樣留著。
- `no-trade-days` 不替已有 bar 的那天寫無成交日。

所以先刪列，再從已存 raw 重建（統籌決定 [6915873985](https://github.com/YiCheng0608/stock-lab/issues/819#issuecomment-6915873985)）。不發請求。

1. **前提**：
   - 用含 #819 的 image（`IMG`）。修正之後研究 DB 的各批回補，包括 #790 的週末交易日，也都要用含 #819 的 image。區間內還有 6 個週末交易日沒補：2007-06-23、2007-09-29、2009-01-10、2009-01-17、2009-06-06、2010-02-06。用舊 image 補，0 價日線會悄悄回來；在修正之前補，第 2 步的數目會對不上。
   - 研究 DB 當下沒有寫入者：`docker ps` 沒有 `research-*`、`task-702-*` 的寫入容器，`maintenance status` 是 `off`。`/data/locks/` 裡的 `.lock` 是 flock 檔，持有者結束後檔案還在，不能拿來判斷。
   - 開維護模式。手動的 `on` 沒有心跳，`off` 之前 backfill 與 backtest 都拒絕起跑，`no-trade-days` 不受影響：

   ```bash
   MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" python -B -m worker.cli maintenance status --data-dir /data
   MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" python -B -m worker.cli maintenance on --reason "#819 0.00 price repair" --data-dir /data
   ```

2. **刪除**：在一個 transaction 裡做，條件寫死。DELETE 之前先在同一個 transaction 裡記下修正前的資料：
   - 這段日期兩個交易所的 `no_trade_days`（印出 `no_trade_before`）。
   - 要刪的（`instrument_id`、`trading_date`）。

   要刪的數目、刪除數或刪除後的數目不是 14,121／14,121／0 時，rollback 並以 exit 1 停下，印出各年的數目。數目都對時，才把修正前的資料寫進 `/data/logs/no-trade-819-before.json`，然後 commit。對不上時不要改常數重跑：把印出的 `no_trade_before`、`before` 與 `by_year` 貼在 Issue 問統籌。

   ```bash
   MSYS_NO_PATHCONV=1 docker run --rm -i --network none -v stock-lab-research:/data "$IMG" python -B - <<'PY'
   import json, sqlite3, sys
   SAVED = "/data/logs/no-trade-819-before.json"
   WHERE = """FROM market_bars WHERE source = 'tpex'
     AND open = 0 AND high = 0 AND low = 0 AND close = 0
     AND trading_date BETWEEN '2007-04-23' AND '2011-11-11'
     AND instrument_id IN (SELECT id FROM instruments WHERE exchange = 'TPEx')"""
   NO_TRADE = """SELECT i.exchange, n.instrument_id, n.trading_date
     FROM no_trade_days n JOIN instruments i ON i.id = n.instrument_id
     WHERE n.trading_date BETWEEN '2007-04-23' AND '2011-11-11'"""
   conn = sqlite3.connect("/data/stock.db", isolation_level=None)
   conn.execute("BEGIN IMMEDIATE")
   no_trade = conn.execute(NO_TRADE).fetchall()
   no_trade_before = {ex: sum(r[0] == ex for r in no_trade) for ex in ("TPEx", "TWSE")}
   keys = conn.execute("SELECT instrument_id, trading_date " + WHERE).fetchall()
   by_year = {}
   for _, day in keys:
       by_year[day[:4]] = by_year.get(day[:4], 0) + 1
   deleted = conn.execute("DELETE " + WHERE).rowcount
   after = conn.execute("SELECT count(*) " + WHERE).fetchone()[0]
   result = {"no_trade_before": no_trade_before, "before": len(keys),
             "by_year": by_year, "deleted": deleted, "after": after}
   if (len(keys), deleted, after) != (14121, 14121, 0):
       conn.execute("ROLLBACK")
       print(json.dumps({**result, "status": "rolled_back"}))
       sys.exit(1)
   with open(SAVED, "w") as out:
       json.dump({**result, "no_trade_keys": no_trade, "deleted_keys": keys}, out)
   conn.execute("COMMIT")
   print(json.dumps({**result, "status": "committed", "saved": SAVED}))
   PY
   ```

3. **重建**：照[跑一批](#跑一批)的 `docker run -d … "${R[@]}" "$IMG"` 跑 `python -B -m worker.cli no-trade-days --start 2007-04-23 --end 2011-11-11`，輸出寫 `/data/logs/no-trade-819.json`。
   - 預期 `status: success`、`missing: 0`、`unmatched: 0`。
   - 輸出的 `rows` 是這段日期兩個交易所現有的列數總和，不是新增數。新增數看第 4 步。
4. **讀回**：以[讀研究 DB 的入口](#讀研究-db-的入口)比對第 2 步存的修正前資料。預期：
   - `no_trade_days` 新增 TPEx 14,121、TWSE 17，移除 0。
   - TPEx 新增的（標的、日期）和刪掉的完全相同。
   - 上櫃四價皆 0 的日線 0 根、部分價格為 0 的 0 根（不限日期）。

   TWSE 的 17 列是 2479 和立（2007-05-02～05-04）與 2494 廣業科（2008-10-01～10-21）。這兩檔的 instrument 是回補後段才建立的，當初那幾天的 collect 寫無成交日時還沒有。這和 #819 無關，統籌接受。不符預期時 exit 1。

   ```bash
   MSYS_NO_PATHCONV=1 docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \
     python -B tools/research/read_db.py --py - <<'PY'
   import json, sys
   saved = json.load(open("/data/logs/no-trade-819-before.json"))
   NO_TRADE = """SELECT i.exchange, n.instrument_id, n.trading_date
     FROM no_trade_days n JOIN instruments i ON i.id = n.instrument_id
     WHERE n.trading_date BETWEEN '2007-04-23' AND '2011-11-11'"""
   BARS = """SELECT count(*) FROM market_bars b JOIN instruments i ON i.id = b.instrument_id
     WHERE i.exchange = 'TPEx' AND """
   before = {tuple(r) for r in saved["no_trade_keys"]}
   after = set(con.execute(NO_TRADE).fetchall())
   added, removed = after - before, before - after
   added_by = {ex: sum(r[0] == ex for r in added) for ex in ("TPEx", "TWSE")}
   tpex_added = {(r[1], r[2]) for r in added if r[0] == "TPEx"}
   deleted = {tuple(r) for r in saved["deleted_keys"]}
   zero = con.execute(BARS + "b.open = 0 AND b.high = 0 AND b.low = 0 AND b.close = 0").fetchone()[0]
   some = con.execute(BARS + "(b.open = 0 OR b.high = 0 OR b.low = 0 OR b.close = 0)").fetchone()[0]
   result = {
       "no_trade_before": saved["no_trade_before"],
       "no_trade_after": {ex: sum(r[0] == ex for r in after) for ex in ("TPEx", "TWSE")},
       "added": added_by, "removed": len(removed),
       "tpex_added_equals_deleted": tpex_added == deleted,
       "tpex_zero_bars": zero, "tpex_some_zero_bars": some,
   }
   ok = (added_by == {"TPEx": 14121, "TWSE": 17} and not removed
         and tpex_added == deleted and zero == 0 and some == 0)
   print(json.dumps({**result, "status": "ok" if ok else "unexpected"}))
   sys.exit(0 if ok else 1)
   PY
   ```

   - 接著跑 `PRAGMA integrity_check`，結果要是 `ok`。17 GB 的副本在 `--memory 3g` 下約 22 分鐘，要在 21:00 之前開始。
   - 讀回的輸出與 integrity_check 的結果貼在 #702 的 AC-8。
   - 最後關維護模式：`… "$IMG" python -B -m worker.cli maintenance off --reason "#819 0.00 price repair done" --data-dir /data`（前綴同第 1 步；`off` 也要 `--reason`）。
5. 之後才跑 `indicators --rebuild`（[跑一批](#跑一批)表下的說明）。它也要等 [#821](https://github.com/YiCheng0608/stock-lab/issues/821) 的除權息。

**副本上的演練**（branch 上的新程式，只讀已存 raw）：

- **照本節命令逐字演練**（2026-11-16 20:43 取的研究副本，volume `task-819_rehearsal`；raw 以 `--mount …,volume-subpath=raw,readonly` 掛研究 volume 的 `raw/`）：
  - 第 1 步：`status` 是 `off`，`on` 之後是 `owner: manual`。
  - 第 2 步：`no_trade_before` 是 TPEx 0、TWSE 5,898，刪除 14,121，committed。
  - 第 3 步：`success`、`missing 0`、`unmatched 0`，約 3 分鐘。
  - 第 4 步讀回：TPEx +14,121、TWSE +17、移除 0，新增的鍵和刪掉的相同，0 價日線 0 根，`status: ok`；`integrity_check` ok（22 分鐘）；`maintenance off`。
  - 同一個副本再跑一次第 2 步：`before 0`，rolled_back，exit 1。
- **另一份副本的逐日比對**（19:44 取的研究副本，用 `replay819.py repair` 刪除並重建，不是本節的腳本）：用新程式重放這段 1,146 天已存的 TPEx `dailyQuotes` raw，比對剩下的 615,959 根 TPEx 日線：列數、開高低收、成交股數、成交金額與 `turnover_status` 逐列相同。沒有標的因此變成沒有日線。
- 腳本與輸出：Windows 主機的 `~/stock-lab-data/evidence/819/`（`SHA256SUMS`）。

### 舊日期 collect 不改寫標的類型與狀態（#838）

官方名單一律是今天抓的：上市、上櫃的公司主檔、ETF 清單，以及上市的 `company/newlisting`（保留 2011 年以來的每一筆上市）。[#838](https://github.com/YiCheng0608/stock-lab/issues/838) 之前，collect 用回補的那一天判斷「上市 60 天內」，再把結果寫回每個既有標的：

- 上市日在回補日前 60 天內的公司，被標成 `ipo`；回補越早的月份越後跑，類型停在最後一次被改的那天。
- 名單上的每個代號，包括 `newlisting` 有、主檔已經沒有的下市公司，狀態都被改回 `active`。

#702 批 5 因此把 8 檔 `ipo delisted` 改回 `active`，另有 23 檔的 `stock`／`ipo` 被翻過來，#786 少寫 194 列 EPS（[#702 提問](https://github.com/YiCheng0608/stock-lab/issues/702#issuecomment-6934972606)）。

**規則**：`pipeline.lists_are_current(score_date)`。

- collect 的日子早於 `latest_weekday(今天)`（台北日期；週末時是上一個星期五）時，名單只用來建新標的。既有標的不改 `instrument_type` 與 `status`；名稱、產業、上市日照舊更新。
- 「今天」在 collect 開始、送請求之前取一次。所以當天的 collect 拖過午夜才寫入，仍算當天。
- 舊日期 collect 建新標的時，`newlisting` 有、主檔沒有、上市日離今天超過 60 天的代號，已經不在今天的名單上。這種標的照 `create_history_instrument` 的規則建成 `transferred`（另一交易所有同代號）或 `delisted`，並寫一列 `instrument_status`；類型照那筆紀錄。
  - 這樣做是因為狀態同步（`plan_instrument_status`）只在 `snapshot_feeds` 的 collect 跑，回補與 catch-up 不跑，不然它們會一直停在 `active`（[#840 review](https://github.com/YiCheng0608/stock-lab/pull/840#issuecomment-7007687965)）。
  - 上市日在 60 天內的，是主檔還沒收錄的新上市，照舊建成 `active`。
- 每日 collect（今天，週末交易日也算）照舊改寫。
- 日線、籌碼的寫入不受影響。dormant 標的的恢復照 `reactivate_dormant` 自己的規則。

**修復已被改掉的列**：[`tools/research/restore_instruments.py`](../../tools/research/restore_instruments.py)。

- 狀態：照 `data_quality` 最新一列 `instrument_status`。每次狀態改變、每個回補建的標的都有這一列，舊的改寫沒有寫。
- 類型（只限 `stock`／`ipo`）：用 DB 裡最新一份名單 capture，以收到那天判斷 60 天內上市（`instrument_repair._latest_lists`，和那天的每日 collect 相同）。名單上沒有的標的不改類型。
- 只改這兩欄；沒有研究標記 `research-db.json` 時 exit 2，正式 DB 不能用它修。
- 預設 dry-run。`--apply --expect-changes N` 在一個 transaction 裡寫入，列數不是 N 就不寫、exit 1。
- `--reference <正式 DB 唯讀副本>` 在每一列附上正式 DB 的值，並列出修完後兩邊共有、類型或狀態仍不同的標的（`differs_from_reference_after`）。正式 DB 每天照今天的名單重寫類型，所以兩邊應該相同。
- 讀不到名單 capture、raw 檔或 reference 時，印 `error`、exit 3，不寫入；列數不符是 exit 1。
- 重跑冪等。
- **為什麼一定要看 reference**：有兩種情況，工具自己判斷不了，都要靠 reference 比對擋下。
  - **重新上市**：下市或轉板的代號重新上市時，狀態變回 `active`，但不會寫 `instrument_status` 列。工具照最新一列，會把它改回 `delisted`／`transferred`。
  - **名單 capture 舊了**：類型以最新一份名單 capture 的日子判斷。capture 比今天舊時，接近 60 天邊界的公司可能這邊是 `ipo`、正式 DB 是 `stock`。輸出的 `lists.<交易所>.age_days` 是 capture 距今的天數，超過 1 天時 `warnings` 會列出來。

**代跑步驟**（研究 DB 同時只有一個寫入者，由 #702 的工程師做；IMG＝含 #838 的 image）：

1. 前提同 [#819 第 1 步](#上櫃舊版-000-價格的修正819)：沒有其他寫入容器，開維護模式。
2. 取一份新的正式 DB 唯讀副本 `$D`（[LOCAL](LOCAL.md#取正式-db-的唯讀副本)），在 21:00 前開始。
3. dry-run：

   ```bash
   MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data -v "$D":/prod:ro "$IMG" \
     sh -c 'python -B tools/research/restore_instruments.py --reference /prod/stock.db > /data/logs/restore-838-plan.json'
   ```

   - 預期 `differs_from_reference_after` 是空的，每一列的 `reference` 都等於修後的值。
   - 不是時不要 apply，把輸出貼在 #702 問統籌。
   - 有 `warnings`（名單 capture 超過 1 天）時，逐列看 `ipo`／`stock` 不同的是不是剛跨過 60 天。
   - exit 3（`error`）時不要重跑 apply，把輸出貼在 #702。
4. apply：同一行加 `--apply --expect-changes <第 3 步的 count>`，輸出寫 `/data/logs/restore-838-apply.json`。
5. 再跑第 3 步一次，預期 `count: 0`、`differs_from_reference_after` 空的，然後關維護模式。
6. 之後才補跑 #786 的 `xbrl-apply` 與 `company-classify`。

**副本演練**（2026-11-17）：

- 研究副本：09:56 用 `copy_db.py` 取的研究副本，volume `t838-research-copy`，2,838 檔；raw 以 `--mount …,volume-subpath=raw,readonly` 掛研究 volume 的 `raw/`；名單 capture 是 11/16 收的。
- 正式副本：AC-2 那份，2,450 檔，最新交易日 2026-11-16。
- 結果：
  - dry-run 53 列，apply 53 列，再跑 0 列。只動 `instrument_type`／`status`，其他欄位與檔數不變。
  - 兩邊共有的 2,450 檔：修前類型或狀態有 53 檔不同，修後 0 檔。
- 53 列的組成：
  - **批 5 的 32 列**：
    - 狀態都回到 #786 副本（批 5 之前）的值，8 檔 `ipo delisted` 都回到 `delisted`。
    - 類型有 23 列回到副本的值。另外 9 列，副本本身就是批 4 回補 2012 年留下的 `ipo`（2012-03～04 上市，例如 2727 王品）；研究 DB 現在的 `stock` 和正式 DB 相同，工具不動它們。
  - **批 1～4 留下的 30 列**：
    - 17 檔 2012～2021 年上市、已下市或轉板的公司被改回 `active`，例如 2867 三商壽、3682 亞太電。
    - 13 檔 2026-09～11 上市的 `ipo` 被改成 `stock`。

正式 DB 沒有這種殘留：比對 `instruments` 與 `data_quality` 最新狀態，0 列不一致（[#838 AC-2](https://github.com/YiCheng0608/stock-lab/issues/838#issuecomment-6935482280)）。每日 collect 每天都會改回類型；正式 DB 也沒有回補到會把下市公司改回 `active` 的日子。

### 官方成交筆數的重讀（#1094）

`market_bars.trade_count`（[官方成交筆數](../DATA_SOURCES.md#官方成交筆數)）在研究 DB 由 `worker.cli trade-count reread` 從已存的 raw 補，0 個請求（[#1094](https://github.com/YiCheng0608/stock-lab/issues/1094)）。

- **對象**：`source` 是 `twse`、`tpex`、`trade_count` 是 NULL 的日線。指數、期貨、美股日線不動。
- **找 raw**：讀日線自己的 `raw_payload_id`，不用 `raw_payloads.data_as_of` 對日期（`STOCK_DAY_ALL` 的 `data_as_of` 是請求日，見 DATA_SOURCES 同一節）。讀法和 `instruments repair` 讀已存 raw 相同：核對 SHA-256 與回報日期，再用 collect 的 parser 解析。只在那份表同一列（交易所、代號、交易日相同）的成交股數等於日線的 `volume` 時寫入。
- **研究 volume 沒有的檔**：[種子列](#建研究-db)與 2024-09-30 以後的列，檔案只在正式 volume。`--fallback-raw-dir /prod/raw`（正式 volume 唯讀掛到 `/prod`）時，這些檔照 `tools/audit/raw_files.py --fallback-raw-dir` 的對法去 `/prod/raw` 讀：Windows 舊路徑與 `/data/raw/…` 都對到同一個相對路徑。
- **寫法**：一個自然月一個 transaction，只補 NULL；中斷後重跑就是續跑，第二次 `written` 是 0。`--from`、`--to`（`YYYY-MM-DD`）不給時是 `twse`、`tpex` 日線的最早到最新一天。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。
- **前提**：研究 DB 先以含 0045 的 image 跑 `init-db`（加一欄、不重寫表）。開跑前看 `docker ps`，沒有其他寫研究 DB 的容器。
- **實測**（2026-11-30，`v1.2.84`，研究 DB 22.9 GB、在 `0052`，[#1094 回報](https://github.com/YiCheng0608/stock-lab/issues/1094)）：
  - 2004-02-11～2026-11-13 共 274 個月，`success`，`written` 8,650,341（上市 5,160,976、上櫃 3,489,365，每年根數等於 [#1093 的覆蓋表](https://github.com/YiCheng0608/stock-lab/issues/1093#issuecomment-7210725240)），`not_written` 是空的。
  - raw 從研究 volume 讀 9,382 份、從 `/prod/raw` 讀 1,028 份（2024-09-30 起的 514 天 × 2 市場）。
  - **耗時** 2,341 秒（約 39 分鐘）。開頭約 94 秒沒有進度行，之後 2004 年每月約 1.5 秒，2013 年起每月 10～18 秒。
  - **記憶體**：`docker stats` 看到的用量最多約 114 MiB。cgroup 的 `memory.peak` 是 1 GiB，等於 `--memory 1g` 的上限，但這個數含讀 DB 的檔案快取；容器沒有被 OOM 殺掉。這次用 `--memory 1g --memory-swap 1g --oom-score-adj 1000` 跑。

```bash
# 換值：IMG＝含 #1094 的 backend image
MSYS_NO_PATHCONV=1 docker run -d --name research-trade-count --network none \
  -v stock-lab-research:/data -v stock-lab_stock-data:/prod:ro -e STOCK_DATA_DIR=/data "$IMG" \
  sh -c 'python -B -m worker.cli trade-count reread --fallback-raw-dir /prod/raw > /data/logs/trade-count.json 2> /data/logs/trade-count.err'
```

輸出一個 JSON：`written`（寫入的根數）、`by_year`（年 × 來源的寫入根數）、`not_written`（沒寫的原因與根數：`raw_file_missing`、`raw_sha256_mismatch`、`raw_rejected`、`no_row_in_raw`、`blank_in_raw`、`volume_mismatch` 等）與前 20 筆 `samples`、`captures_read`（從研究 volume、從 `/prod` 讀的 raw 份數）、`seconds`。有任何一根沒寫就是 `partial`（exit 2），`failed` 是 exit 1。進度每個月一行 JSON 寫在 stderr（`month`、`written`、累計的 `not_written`、`seconds`），例如 `tail -n 3 /data/logs/trade-count.err`。

### 壓縮舊 raw（#1439）

新抓的 raw 直接存成 `<sha256>.json.gz`（[DATA_SOURCES](../DATA_SOURCES.md#官方來源)）；之前存的未壓縮 `<sha256>.json` 由 [`tools/ops/raw_compress.py`](../../tools/ops/raw_compress.py) 就地轉換（選項與輸出見 [CLI](CLI.md#測試與驗證)）。`raw_payloads` 不改，各 reread／backfill 與 `tools/audit/raw_files.py` 兩種檔都讀。

- **前提**：研究 volume 用的 image 要含 #1439 的讀取端（任何讀研究 raw 的容器都是），否則轉過的檔讀不到（[版本回退](../RELEASE.md#版本回退)）。
- **單一寫入者**：轉換會刪改研究 volume 的 raw 檔。開跑前看 `docker ps`，沒有 `research-*` 容器在跑；跑的期間不開新的研究批次。兩個轉換不會同時跑：工具持有 `raw/.raw-compress.lock`，第二個會拒絕（exit 2）。
- **時段**：工具自己在台北 21:15～23:30 與偶數整點前後 10 分鐘拒絕開跑，跑到 21:30 在下一檔之前停（當晚 daily 成功後[提早放行](COORDINATOR_REFERENCE.md#daily-時段的放行)，容器要[掛日誌目錄](#回補怎麼跑)；它會自己停，不必帶 `STOCK_RUN_MINUTES`）；停了重跑即續跑。
- **驗收**：轉換前後各跑一次 `tools/audit/raw_files.py --db /data/stock.db --fallback-raw-dir /prod/raw`（[LOCAL](LOCAL.md#讀-raw-的工具)），`damaged` 與各 `by_state` 數相同；`df` 記 VM 可用空間的變化；抽一個 reread 工具（例如 `events reread --dry-run` 或 `trade-count reread`）確認讀得到轉過的檔。

```bash
# 換值：IMG＝含 #1439 的 backend image。先 --dry-run 看會轉幾檔、省多少
MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" \
  python -B tools/ops/raw_compress.py --raw-dir /data/raw --dry-run --limit 1000
MSYS_NO_PATHCONV=1 docker run -d --name research-raw-compress --network none \
  -v stock-lab-research:/data "$IMG" \
  sh -c 'python -B tools/ops/raw_compress.py --raw-dir /data/raw > /data/logs/raw-compress.json 2> /data/logs/raw-compress.err'
```

### 研究工具的分段

研究工具預設的分段是探索段 2024-09-30～2025-12-31、驗證段 2026-01-01 起（`evidence_lib.SEGMENTS`）。要在研究 DB 上用回補的範圍，兩段都要以 `--segment` 給（`<exploration|validation>:<第一天>:[最後一天]`，探索段要在驗證段開始前結束）：

```bash
python -B tools/research/feature_evidence.py --db /data/stock.db --out /data/out/fe \
  --segment exploration:2019-01-02:2019-12-31 --segment validation:2020-01-02:2020-01-31
```

這裡的 `--segment` 只是讓既有的兩個工具能在研究 DB 上指定日期（例如確認工具讀得到回補的資料）。新策略探索的分段已在 [策略證據「分段」](../spec/evidence.md#分段) 寫死（探索段到 2019-12-31、驗證段 2020-01-02～2024-09-27，[#697](https://github.com/YiCheng0608/stock-lab/issues/697)），探索工具另開單，參數寫死在程式裡；回補完成前不要在回補的歷史上跑整段的特徵證據（#692 決定）。`portfolio_research.py --hypothesis` 的凍結假設不接受 `--segment`。

### 研究工具的日線排除清單

[`tools/research/bar_exclusions.json`](../../tools/research/bar_exclusions.json) 列出研究工具不讀的股票日線（[#839](https://github.com/YiCheng0608/stock-lab/issues/839)）。DB 不改，日線照樣存著。

**誰讀這份清單**：`research_report.benchmark_universe` 與 `benchmark_bars` 是 `stock`／`ipo` 日線的同一個查詢，兩個都跳過清單裡的列。用到它們的工具都不會讀到這些列：
- `evidence_lib.load_panel`：`feature_evidence`、`candidate_scorecard`。
- `portfolio_research.load_market`：`explore_research`、`mainstream_research`、`trade_research`、`portfolio_research`、`backtest_baseline`（#1604；panel 以 `capital_reduction=True` 讀，另照名單日讀 `events` 的重大訊息、`monthly_revenues`、題材成員（`group_memberships`、`theme_groups`），以及 `instruments.status`（下市、轉板股的出場）與 `ai_list_readings`、`ai_list_picks`（真實推送的日子））、`same_pool_compare`（#1608；讀 `copy_db.py` 的正式 DB 副本，不讀研究 DB；panel 以 `capital_reduction=True` 讀，另讀存下的池（`candidate_pool_runs`、`candidate_pool_items`）、`ai_list_readings`、`ai_list_picks`、`instruments.status`，重建池對照照 `backtest_baseline.rebuild_day` 讀）、`round59_research`（#1607；panel 以 `capital_reduction=True`、`fundamentals=True` 讀（多讀 `monthly_revenues` 與 `fundamental_snapshots` 的 EPS），候選池照 `backtest_baseline.rebuild_day` 在名單日讀 `events` 的重大訊息、`monthly_revenues`、題材成員，另讀 `instruments.status`（下市、轉板股的出場與已下市公司的先決條件）；不讀 `ai_list_readings`）、經 `trade_research.load` 讀的 `round4_research`，以及經 `explore_research.load_context` 讀的 `round5_research`、`round6_research`、`round7_research`、`round8_research`、`round9_research`（#926；B2 的下市、轉板股最後一根日線同 `trade_research.load`，也用 `last_kept_bars` 扣掉清單）、`round10_research`（#936；F1、F4 經 `round9_research.trade_context`，同 B2）、`round11_research`（#953；L1 經 `round9_research.trade_context`，同 B2）、`round12_research`（#962；J3 經 `round9_research.trade_context`，同 B2）、`round13_research`（#968）、`round14_research`（#978）、`round15_research`（#984；P2 另讀 `fundamental_snapshots.data_json` 與 `instruments.status`）、`round16_research`（#994；N2 另讀 `fundamental_snapshots.data_json` 與 `instruments.status`，N3 另讀整份副本的交易日曆，只有日期）、`round17_research`（#1008；A1 另讀 `fundamental_snapshots.data_json` 與 `corporate_actions.stock_dividend_ratio`，A1、A2 的對照基準另讀 `instruments.status`）、`round18_research`（#1029；G1 另讀 `fundamental_snapshots.data_json` 與 `instruments.status`，和 P2、N2、A1 的重疊另照各自工具讀 `fundamental_snapshots.data_json` 與 `corporate_actions.stock_dividend_ratio`）、`round19_research`（#1047；D2 的 EPS 是 panel 的季報 EPS，D2 的下市、轉板股檔次另讀 `instruments.status`，和 P2 的重疊另照 `round15_research.load_statements` 讀 `fundamental_snapshots.data_json`）、`round20_research`（#1057；AB2 的重大訊息是 panel 的清單，AB1 與 P2 共用 `round15_research.load_statements` 讀的 `fundamental_snapshots.data_json`，G1 的重疊另照 `round18_research.load_nonop_statements` 讀，對照基準與之後下市的比例另讀 `instruments.status`，產業數與 Y4 的重疊另讀成員表）、`round21_research`（#1067；AD1 的公告日是 panel 的重大訊息清單，P1 的重疊用 panel 的季報 EPS，對照基準另讀 `instruments.status`）、`round22_research`（#1080；AE1 的公告日是 panel 的重大訊息清單（`round21_research.announced`），逐筆的下市、轉板股最後一根日線同 `trade_research.load`（`round9_research.trade_context`，用 `last_kept_bars` 扣掉清單），對照基準另讀 `instruments.status`，和 AD1 的重疊用 panel 的季報 EPS（AD1 名單裡 P1 的那一份））、`round23_research`（#1107；AF1 另讀 `valuation_daily` 在事件日的列，AF2 另讀 `quarterly_statements`，AF1 的金融業檔數另讀 `fundamental_snapshots` 的 `mops_t163sb04` 列的 `report_format`，和 AB1 的重疊照 `round15_research.load_statements` 讀 `fundamental_snapshots.data_json`，和 X4 的重疊用 panel 的季報 EPS，下市、轉板股的檔次另讀 `instruments.status`）、`round24_research`（#1116；AG2 另讀 `quarterly_statements`（含 `cash`），和 AF1 的重疊照 `round23_research.load_valuations` 讀 `valuation_daily` 在事件日的列，和 AF2 的重疊用同一份 `quarterly_statements`，下市、轉板股的檔次另讀 `instruments.status`）、`round25_research`（#1123；AH1 另讀 `quarterly_statements`（含 `total_liabilities`），和 AG2 的重疊用同一份 `quarterly_statements`（含 `cash`），和 AF1 的重疊照 `round23_research.load_valuations` 讀 `valuation_daily` 在事件日的列，下市、轉板股的檔次另讀 `instruments.status`）、`round26_research`（#1126；AJ1 另讀 `foreign_holdings_daily`（`foreign_held_pct`，只讀標的自己交易所的 `source`），和 X5 的重疊用 panel 的成交金額，下市、轉板股的檔次另讀 `instruments.status`）、`round28_al1_research`（#1193；AL1 另讀 `index_constituent_changes` 的定審列（`add`／`delete`），名單裡之後下市的檔數另讀 `instruments.status`）、`round28_al2_research`（#1194；AL2 另讀 `insider_holdings_monthly`（`source`＝`siis_irb110` 的 `director_increase`、`director_decrease`、`shares_issued`、`data_as_of`）與 IRB110 回補在 `ingestion_runs` 的狀態，配股與 A1 的名單照 `round17_research` 讀（`load_stock_dividends` 的 `corporate_actions`、`load_share_statements` 的 `fundamental_snapshots`），下市、轉板股的檔次另讀 `instruments.status`）、`round29_research`（#1207；AM1 另讀 `insider_holdings_monthly`（`source`＝`siis_irb110` 的 `manager_held`、`shares_issued`、`director_held_pct`、`data_as_of`），事件日與 IRB110 回補在 `ingestion_runs` 的狀態照 `round28_al2_research` 讀（`load_files`、`load_runs`），名單的成交金額名次分位用 panel 的成交金額，下市、轉板股的檔次另讀 `instruments.status`）、`round30_research`（#1240；AN1 另讀 `day_trade_daily`（`day_trade_shares`、`data_as_of`、`source`，只用標的自己交易所的 `source`：`twse_twtb4u`、`tpex_intraday_stat`；`--coverage-only` 另讀 `trading_date` 數和 `data_as_of` 不同的列與兩個 `source` 都有列的列），分母是日線的成交股數，名單的成交金額名次分位與 V1、Y2、Z2 的排序用同一份 panel，下市、轉板股的檔次另讀 `instruments.status`）、`round32_research`（#1264；AQ2 另讀 `quarterly_statements`（`rd_expense_ytd`、`operating_expense_ytd`、`selling_expense_ytd`、`admin_expense_ytd`、`operating_income_ytd`、`total_assets` 與 `data_json` 的 `not_applicable`、產業碼），金融格式以 `not_applicable` 判、不讀 `fundamental_snapshots`，和 AH1、AG2 的重疊用同一份 `quarterly_statements`（含 `total_liabilities`、`cash`），和 AB1 的重疊照 `round15_research.load_statements` 讀 `fundamental_snapshots.data_json`，和 AF1 的重疊照 `round23_research.load_valuations` 讀 `valuation_daily` 在事件日的列，名單的成交金額名次分位用同一份 panel，下市、轉板股的檔次另讀 `instruments.status`）、`round33_research`（#1287；AR2 另讀 `corporate_decisions`（`source`＝`mops_t05st02`、`rule_version`＝`board_decision_v1` 的 `kind`、`announced_date`、`announced_time`、`instrument_id`）與 `trading_halts`（`halt_start`、`resume_date`），和 A1 的重疊照 `round17_research` 讀（`load_share_statements` 的 `fundamental_snapshots`、`load_stock_dividends` 的 `corporate_actions`），下市、轉板股的檔次另讀 `instruments.status`）、`round34_research`（#1294；AU1 的重大訊息是 panel 的清單（`events`，含 #1277 補的 `details_json.reread` 列，不看該欄、轉板股的雙列照 `instrument_id` 各算各的），名單就是 `round20_research.plan_ab2` 的 AB2 名單，之後下市的比例另讀 `instruments.status`，Y4 的重疊另讀成員表）、`model_research`（#1297；AV1、AV2 的特徵面板 `model_features` 另讀 `securities_lending_daily`、`shares_outstanding_daily`（各交易所自己的來源）、`valuation_daily`、`foreign_holdings_daily`、`quarterly_statements`（總資產、稅後淨利與有息負債的欄位）、`corporate_actions` 的配股、`instruments.status` 與成員表；panel 的重大訊息清單不用、讀到就清空，日線照 panel 讀，AV2 的標的與 H2、X4 的重疊都讀這份）、`round37_research`（#1339；AX1 另讀 `trading_halts`（`id`、`instrument_id`、`halt_start`、`resume_date`、`reason_detail`，`details_json` 的停止買賣前收盤與恢復買賣參考價只用於 `--coverage-only` 的另列）與 `capital_reduction_terms`（以 `trading_halt_id` 對上的 `new_shares_per_thousand`）；第 2 版起 panel 以 `capital_reduction=True` 讀（#1343），`load_market` 另讀 `trading_halts`（`id`、`instrument_id`、`exchange`、`halt_start`、`resume_date`、`reason_detail`、`details_json` 的停止買賣前收盤與恢復買賣參考價；第 3 版起只讀 `reason` 是 `capital_reduction` 或 `par_value_change` 的列，#1349）給減資與面額變更停止買賣的還原因子，和 A1、AR2 的重疊照 `round33_research.load` 讀（`corporate_decisions`、`load_share_statements` 的 `fundamental_snapshots`、`load_stock_dividends` 的 `corporate_actions`），之後下市的檔次另讀 `instruments.status`）、`round39_research`（#1371；AZ1 另讀 `director_shortfall_monthly`（`source`＝`siis_irb100` 的 `period_month`、`market`、`symbol`、`instrument_id`、`shares_issued`、`director_shortfall`、`data_as_of`）與 IRB100 回補在 `ingestion_runs` 的狀態，另列另讀同一張表 `source`＝`siis_irb210` 的 `period_month`、`symbol`；panel 以 `capital_reduction=True` 讀（同 `round37_research` 第 3 版），AL2 的名單、`dir_net_buy` 與 A1 的名單照 `round28_al2_research.load` 讀（`insider_holdings_monthly`、`load_stock_dividends` 的 `corporate_actions`、`load_share_statements` 的 `fundamental_snapshots`），之後下市、轉板的件數另讀 `instruments.status`）、`round40_research`（#1386；BA1 另讀 `fund_holdings`（`disclosure`＝`top10_monthly`、`fund_type`＝`AA1` 的 `period`、`fund_name`、`rank`、`asset_kind`、`instrument_id`、`nav_pct`、`available_date`，與對到的 `instruments.instrument_type`）與 `shares_outstanding_daily`（`model_features.load_shares`，每個交易所只讀自己的來源）；panel 以 `capital_reduction=True` 讀、從 2021-01-01 起（同 `round39_research` 的還原），J2 的名單照 `round12_research.rank_j2` 在同一份 panel 上算，轉板的件數另讀 `instruments.status`）、`round41_research`（#1394；BB1 另讀 `stock_futures_daily`（`trade_date`、`contract`、`instrument_id`、`near_month`、`close`、`open_interest`，只用 `XXF` 的代號）、`corporate_actions` 的除權息列（經 `research_report.load_actions`，現金股利或配股 > 0 的列）與 `instruments` 的 `instrument_type`、`exchange`（另列的上市、上櫃與 ETF 件數）；panel 以 `capital_reduction=True` 讀（同 `round39_research`），`basis_5` 用 panel 的未還原收盤，B1 的名單與 `short_margin_ratio` 照 `round9_research` 讀（panel 的融資融券餘額），X6 的名單照 `explore_research` 讀（成交金額與三大法人）；`large_trader_positions`、`option_daily_summary`、`taifex_contracts` 不讀）、`round42_research`（#1401；BC1 另讀 `management_changes`（`rule_version`＝`management_change_v2` 的 `instrument_id`、`announced_date`、`announced_time`、`role`、`change_hint`、`amendment`、`title`）與 `instruments.status`（下市、轉板股的檔次）；panel 以 `capital_reduction=True` 讀（同 `round39_research`），AU1 的名單（`no_news_20`）照 `round34_research` 讀（panel 的重大訊息清單）；`--coverage-only` 和登記段的對照另讀 `management_changes` 到 2024-12-31，不讀日線）、`round43_research`（#1413；BD1 另讀 `margin_ratio_adjustments`（`id`、`source`、`exchange`、`instrument_id`、`start_date`、`resume_date`、`financing_cut`、`reasons_json`、`readable`、`detail_json`）、`instruments.exchange` 與 `margin_lists`（`exchange`、`trading_date`、`members_json`，只用 `O` 註記的另列）；panel 以 `capital_reduction=True` 讀，含融資餘額（同 F3））、`round46_research`（#1474；BG2 另讀 `block_trades`（`trade_date`、`instrument_id`、`price`、`shares`，`trade_kind` 只用於另列）與 `instruments` 的 `exchange`、`instrument_type`；panel 以 `capital_reduction=True` 讀，D 日收盤讀未還原的 `Market.raw`）、`round47_research`（#1495；BH2 另讀 `governance_evaluations`（`edition`、`group_name`、`status`、`pct_to`、`instrument_id`、`available_date`，`available_date` ≤ 段末的列）、`foreign_holdings_daily`（`foreign_held_pct`，只讀標的自己交易所的 `source`，只用於和 AJ1 的重疊，照 `round26_research.load_foreign`）與 `instruments` 的 `exchange`、`status`、`symbol`（上市、上櫃的檔數，持有中下市、轉板的判準）；panel 以 `capital_reduction=True` 讀，和 X5 的重疊用 panel 的成交金額）、`round48_research`（#1501；BJ1 另讀 `warrant_underlying_daily`（`instrument_id`、`trade_date`、`call_amount`、`put_amount`、`put_count`，`call_volume`、`put_volume`、`call_count` 只用於另列；只讀 `rule_version`＝`tpex_warrants_v2`、`source`＝`tpex_dailyquotes_warrant` 的列）、`warrants`（`name`、`first_date`、`last_date`、`kind`、`instrument_id`、`unmatched_reason`，只用於覆蓋缺口的件數）與 `instruments` 的 `exchange`、`instrument_type`；panel 以 `capital_reduction=True` 讀）、`round49_research`（#1523；BL1 另讀 `io_flows`（登記的表別的全部列，`U` 只取中間投入區塊）、`io_sectors`、`ingestion_runs` 的 io_tables manifest（`status`、`file_date`、`file_sha256`、`cells`、`text_cells`）、#779 成員表與 `tools/research/io_sector_map.json`；panel 以 `capital_reduction=True` 讀）、`round50_research`（#1538；BM1 另讀 `quarterly_statements`（`announcement_date`、`period_end`、`source`、`advance_receipts`、`contract_liabilities_current`、`total_assets` 與 `data_json` 的產業碼、`deadline_rule`，`announcement_date` ≤ 段末的列；和 AF2 的重疊另讀同一份的 `operating_income_ytd`、`cfo_ytd`，照 `round23_research.accruals_4q`）、#779 成員表（名單的產業分布）與 `instruments.status`（下市、轉板股的檔次）；panel 以 `capital_reduction=True` 讀）、`round55_research`（#1576；BU1 另讀 `patent_grants`（`announce_date`、`available_date`、`kind`、`certificate_number`、`instrument_id`、`parent_instrument_id`，`announce_date` ≤ 段末的列，申請人名稱不讀）、`quarterly_statements` 的 Q4 列（`source`＝`mops_tifrs_zip`、`fiscal_period`＝`Q4` 的 `announcement_date`、`period_end`、`rd_expense_ytd` 與 `data_json` 的產業碼、`not_applicable`），和 AQ2、AG2、AH1 的重疊照 `round32_research.load_quarter_statements` 讀同一張表，和 AB1 的重疊照 `round15_research.load_statements` 讀 `fundamental_snapshots.data_json`，和 AJ1 的重疊照 `round26_research.load_foreign` 讀 `foreign_holdings_daily`、#779 成員表（名單的產業分布）與 `instruments` 的 `name`、`status`（KY 的檔數、下市、轉板股的檔次）；panel 以 `capital_reduction=True` 讀）、`round56_research`（#1588；BV1 另讀 `quarterly_statements`（`source`＝`mops_tifrs_zip`、`announcement_date` ≤ 段末的列：`period_end`、`total_assets`、`total_liabilities`、`cash`、短期投資 7 欄、`other_current_financial_assets`、有息負債 5 欄與 `data_json` 的產業碼 `$.industry_code`、外國發行人期限 `$.deadline_rule`，租賃負債不讀）與 panel 的 `monthly_revenues`（`announcement_date` ≤ 段末），重疊照 AF2、P2、AB1、AG2、AH1、BM1、X7、A2、AV1 各自的工具讀它們的表（AV1 另讀 `valuation_daily` 事件日當天的列、`shares_outstanding_daily`、`foreign_holdings_daily`、`corporate_actions`、借券與當沖）、#779 成員表（名單的產業分布）與 `instruments.status`（下市、轉板股的檔次與對照基準）；panel 以 `capital_reduction=True` 讀）、`round61_research`（#1783；CE1 另讀美國專利 `us_patents`、`us_patent_assignees`、`us_patent_classes`（`cpc_current`；核准日 2008-01-01～段末），重疊照 `round55_research` 讀 `patent_grants`、`quarterly_statements`、照 `round49_research` 讀產業關聯表，#779 成員表與 `instruments.status`；panel 以 `capital_reduction=True`、`join_transfers=True` 讀）、`round64_research`（#1791；CH1 另讀 `xbrl_investees`（`fiscal_period`＝`Q4`、`announcement_date` ≤ 段末的列，欄位見 `round64_research.INVESTEE_COLUMNS`；段末之後才公告的只讀公告日）與 DB 旁的 `patent_gazette/name_map.json`，和 CE1、BL1、L4、M1、BX3 的重疊照 `round61_research` 讀，#779 成員表與 `instruments.status`；panel 以 `capital_reduction=True`、`join_transfers=True` 讀）、`round65_research`（#1810；CJ1 另讀四張美國專利表：公司的發明專利、它們的引證與被引專利的類別（`cpc_current`），先核對名稱對照的雜湊與四張表的列數；和 CE1、BU1、AQ2、AB1 的重疊另讀 `patent_grants`、`quarterly_statements`、`fundamental_snapshots`，#779 成員表與 `instruments.status`；panel 以 `capital_reduction=True`、`join_transfers=True` 讀）、`round66_research`（#1822；CK1 另讀 `trademark_registrations`（`round66_research.MARK_FIELDS`，權利人名稱不讀）、`quarterly_statements` 的 Q4 `total_assets` 與 DB 旁的 `patent_gazette/name_map.json`，先核對名稱對照檔的版本與商標表的列數、雜湊，總資產只核對表與欄在不在、沒有版本核對；和 BU1、AQ2、CJ1 的重疊另讀 `patent_grants`、`quarterly_statements`、四張美國專利表，#779 成員表與 `instruments.status`；panel 以 `capital_reduction=True`、`join_transfers=True` 讀）、`round57_research`（#1592；BW1 另讀 `shares_outstanding_daily`（`model_features.load_shares`：`instrument_id`、`trading_date`、`shares_issued`、`source`，`trading_date` ≤ 段末、本交易所的來源）與 `market_bars` 裡 `volume` 是 NULL 的 `instrument_id`、`trading_date`，和 AN1 的重疊照 `round30_research.load_day_trades` 讀當沖，和 AF1 的重疊照 `round23_research.load_valuations` 讀估值、#779 成員表（名單的產業分布）與 `instruments.status`（下市、轉板股的檔次）；panel 以 `capital_reduction=True` 讀）、`round58_research`（#1606；第五十八輪 BX1～BX4，對照 S0 的短線池照 `backtest_baseline.short_entries` 重建，另讀 `market_bars` 的 `turnover`、`turnover_status`（BX1 的母體、BX4 的集中度）、#779 成員表（BX3、BX4 的產業）與 `instruments.status`（下市、轉板股的出場），名單日在 2026-10-17 以後另讀題材成員；panel 以 `capital_reduction=True` 讀、讀到段末為止）。
- `research_report` 的基準一。
- 另外直接數 `market_bars` 的三處，也用 `research_report.excluded_bar_counts`／`last_kept_bars` 扣掉清單裡的列：`trade_research` 的 `bar_count`（起日前的日線數）與下市、轉板股的最後一根日線，以及 `explore_research.delisted_count`。研究 DB 上有 13 檔上櫃股的日線全在 2007-04-23～11-30，工具讀不到它們。

被排除的那幾天，這些標的就是沒有日線：前瞻報酬照「N 個交易日都要有日線」不可比；回看用的是剩下的日線根數。不讀這兩個函式的工具不受清單影響：
- `exit_research`、`backtest_research` 讀產品訊號的日線。
- `regime_report`、`index_condition_report` 只讀指數、台指期。
- `synthetic_history` 從正式副本產生合成 DB，只算日線列數。

**每一列**：
- 欄位：交易所、代號（`null`＝這個交易所的全部 `stock`／`ipo`）、`first`～`last`（`first` 是 `null` 時，從第一根日線算起）、原因、依據的 raw id 與決定連結。
- 原因只有兩種：
  - `code_reuse`：代號重用。
  - `no_corporate_actions`：這段沒有除權息來源。
- `code_reuse` 的列只在 DB 有舊公司時才排除，也就是這個代號在 `old_company_last` 以前有日線。正式 DB 副本只有新公司，不會被排除。

| 交易所 | 代號 | 排除 | 原因 |
|---|---|---|---|
| TWSE | 2432 | 第一根～2024-05-28 | 舊公司 2004-02-11～2008-08-25；倚天酷碁-創 2023-05-31 上市，前 240 根到 2024-05-28 |
| TPEx | 6130 | 第一根～2013-02-26 | 亞全 2007-04-23～2008-11-28；基因 2011-12-15 起，前 240 根到 2013-02-26 |
| TPEx | 4415 | 第一根～2016-05-19 | 美嘉電 2007-04-23～2011-11-07；台原藥 2015-04-14 起，前 240 根到 2016-05-19 |
| TPEx | 全部 | 2007-04-23～2007-11-30 | 沒有除權息事件（見[下市與轉板的標的](#下市與轉板的標的)的除權息） |

**代號重用為什麼多排除 240 根**（[6915138263](https://github.com/YiCheng0608/stock-lab/issues/702#issuecomment-6915138263)）：
- `indicators --rebuild` 與研究工具的回看都照日線根數算，不看日期。新公司的前 N 根，回看會接到舊公司的日線。
- 研究工具最長的回看是 240 根：`high_gap_240`、M1、M2 的 240 日報酬。
- 240 根的最後一天，是用研究 DB 2026-11-20 的日線數出來的，寫死在清單裡。

**改清單**：改 JSON，同一個 PR 改這一節與 `backend/tests/test_research_bar_exclusions.py` 的預期。

### 研究工具的轉板銜接（#1648）

研究工具載入時可以把轉板的兩個標的接成一個序列（[#1648](https://github.com/YiCheng0608/stock-lab/issues/1648)，[#1645 決定](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839936901)第 3 點）。DB 不改。**預設關**，關的時候各工具的輸出和以前 byte 相同；要開的假設在登記的實作釋義寫明（[策略證據的共同口徑](../spec/evidence.md#共同口徑)）。

**配對**（`research_report.transfer_pairs`，規則同 [#1645 AC-2](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839843653)）：每個 `status='transferred'` 的 `stock`／`ipo`，和另一交易所同代號的 `stock`／`ipo`，下面四點都成立才接：
1. 另一交易所恰好有 1 個同代號的標的。
2. 舊標的最後一根和新標的第一根日線之間沒有其他交易日（交易日以指數日線的日期數）。
3. 新標的第一天開盤 ÷ 舊標的最後收盤，和 1 的差在新標的第一天的漲跌幅限制內（2015-06-01 以前 7%，之後 10%）。
4. 名稱 NFKC、去空白、去尾端 `*` 後相同；不同的要在白名單裡，舊名、新名與新標的第一天都對得上。

配對看兩個標的全部的日線，和工具讀的期間無關，所以每個工具接的是同一批。

**白名單**：[`tools/research/transfer_links.json`](../../tools/research/transfer_links.json)，#1645 逐對看過、判斷是同一家的名稱不同的 8 對：

| 舊標的 | 新標的 | 新標的第一天 | 判斷 |
|---|---|---|---|
| TPEx 4104 東貿 | 佳醫 | 2007-12-31 | 更名 |
| TPEx 6230 超眾 | 尼得科超眾 | 2010-09-16 | 更名 |
| TPEx 9946 三發 | 三發地產 | 2013-09-17 | 更名 |
| TPEx 4912 F-聯德 | 聯德控股-KY | 2015-05-21 | 改控股公司，法人可能不同（#1645 沒查） |
| TPEx 4927 F-泰鼎 | 泰鼎-KY | 2015-09-08 | `F-` 改 `-KY` |
| TPEx 1256 F-鮮活 | 鮮活果汁-KY | 2016-03-17 | `F-` 改 `-KY` |
| TPEx 2636 台驊 | 台驊控股 | 2016-12-22 | 改控股公司，法人可能不同（#1645 沒查） |
| TWSE 6423 億而得-創 | 億而得 | 2026-01-22 | 創新板轉上櫃，去「-創」 |

不相接的 7 對（2009 年以前上市轉上櫃）不接；不在白名單的名稱不同對也不接。改白名單：改 JSON，同一個 PR 改這張表與 `backend/tests/test_research_transfers.py` 的預期。

**接起來時各資料怎麼讀**：
- **日線**：舊標的的日線改記在新標的的 id 下（`benchmark_universe`／`benchmark_bars` 的 `join_transfers`），舊標的不在 panel 裡；日線排除清單照樣先排除。
- **還原因子**：舊標的到最後一根為止的除權息掛到新標的，接點前的日線也乘新標的之後的事件（`load_actions`）；舊標的在最後一根之後的除權息列不用，那一天新標的自己有一列（3454 晶睿 2011-07-27 兩邊各一列）。減資、面額變更停止買賣（`capital_reduction=True`）同樣掛到新標的。
- **依日期的來源**（籌碼與融資融券、借券與當沖、發行股數、成交金額、重大訊息）：舊標的的列取到它最後一根，新標的的列從它第一根起，接點前後各是原交易所的來源（`Transfers.owner_map`）。新標的在第一根之前的列不用（例如 4739 康普新標的 2017-09-07 有一列融資，那天用舊標的的列）。發行股數依當天的交易所選來源（`model_features.load_shares_joined`、`Panel.exchange_on`），融資融券名單同樣依當天的交易所查。
- **月營收、季報**：兩個標的的列都讀，同一期兩個標的都有時留新標的的列（同一標的同一期末有兩列、`fiscal_period` 不同的，照不接時一樣都留）；舊標的的值在新標的那一期的列裡找不到就停下並列出（`TransferConflict`）。2026-12-18 研究 DB 上同一期兩份的月營收 2,105 列、季報 737 列，值都相同；季報有 2 列公告日不同，取新標的的公告日。
- **出場與對照欄**：接上的舊標的不在 panel 裡，所以 `trade_research` 不會以「轉板」出場，依 `instruments.status` 算「之後下市、轉板」的對照欄也不會把它算成消失；沒接上的轉板照舊。
- **輸出**：`Panel.transfers.summary()` 列出接了幾對、各對的舊標的最後一根與新標的第一根，以及沒接的對與原因；`trade_research` 開的時候寫進報告表頭的 `transfers`。

**哪些載入有這個參數**：`evidence_lib.load_panel`、`portfolio_research.load_market`、`explore_research.load_context`、`trade_research.load`（`JOIN_TRANSFERS`）。發行股數用 `model_features.load_shares_joined`（沒接時就是 `load_shares`）；`load_shares` 本身不改，第五十七輪的 `definitions_sha256` 含它的原始碼雜湊。其他工具自己依 `instrument_id` 讀的表（估值、當沖、外資持股、`quarterly_statements` 等）沒有改，新的工具要開這個選項時，那些表也要照 `Transfers.owner_map` 換 id。

## 官方產業的逐月成員表

研究用的「T 日屬於哪個官方產業」，給第三輪 M1、M2（[策略證據「官方產業的成員」](../spec/evidence.md#第三輪m1m2)）與第四輪 C1（[第四輪：C1～C4](../spec/evidence.md#第四輪c1c4)）。由 [`tools/research/industry_members.py`](../../tools/research/industry_members.py) 從官方的分產業收盤行情產生，不寫進研究 DB（[#779](https://github.com/YiCheng0608/stock-lab/issues/779)）。

**來源**：每月最後一個交易日 D，兩個市場各取每個產業代號那一天的收盤行情。
- 上市：TWSE `MI_INDEX?date=<D>&type=<代號>`。
- 上櫃：TPEx 舊版 `stk_wn1430_result.php?d=<民國 D>&se=<代號>`。新版 `dailyQuotes` 不分產業，帶 `type` 也回全部。
- 表裡是當天掛牌的全部股票，含停牌、沒成交、之後下市的公司。
- 產業：上櫃是**當時**的分類；上市是**現在（或下市前最後）的分類回填**，見下面的限制。
- D 由 TWSE `type=01`（水泥）決定：從月底往前，第一個有列的平日。

**為什麼不用別的**：
- **`group_memberships`**：現行分類往回填（[下市與轉板的標的](#下市與轉板的標的)）。
- **MOPS 月營收頁（`t21sc03`）**：用今天的公司名單重新產生，舊頁沒有任何下市公司，產業也是現在的。2013-01～2024-09 的 563 頁裡，研究 DB 的 150 檔下市、19 檔轉板標的一檔都沒有（#779 [6894170671](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6894170671)）。
- **MOPS 公司基本資料（`t05st03`）**：下市公司只回舊大類或沒有資料。
- 2015-01-05 實測，TPEx 其他電子類 39 檔中，有 8 檔現在被分到別的產業，6 檔不在 MOPS 頁上（[6894326371](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6894326371)）。

**一列**：`snapshot_date`、`exchange`（`TWSE`／`TPEx`）、`industry_code`、`category`（回應的類別名稱原文）、`group_label`、`group_id`、`symbol`、`name`、`retroactive_category`。
- `retroactive_category` 是 `true` 的列：上市 35 綠能環保、36 數位雲端、37 運動休閒、38 居家生活，`snapshot_date` 在 2023-07-03 以前。這四類是那天才新增的，舊日子的成員是事後分類。manifest 的 `retroactive_rows` 是這種列的數量。
- `group_label` 是產品 `app.taxonomy` 的英文標籤，`group_id` 是 `canonical_group_id("industry", group_label)`。兩個市場同標籤的產業是同一個族群。
- 對照表寫死在工具的 `GROUP_LABELS`／`CATEGORY_NAMES`／`CODE_PERIODS`，三者都進 `definitions_sha256`。工具不 import 產品，`backend/tests/test_industry_members_tool.py` 會和產品的表比對。
- 上櫃 18 貿易百貨併入上市的 `Wholesale and Retail`。
- 上櫃 34 電子商務只在 2023-07-03 以前出現，產品沒有對應標籤，記成獨立族群 `E-commerce`。
- 存託憑證（上市 `type=9299`）、管理股票（上櫃 `se=80`）不是產業，不抓。
- 上櫃 33 農業科技、34 電子商務的回應有列，但 `category` 是空字串。`CATEGORY_NAMES` 只對這兩個代號寫成「空」，其他代號回空類別名照樣算失敗；主檔這兩類的 `category` 是空字串（[6904909658](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6904909658)、決定 [6904973827](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6904973827)）。

**各時期抓哪些代號**（`CODE_PERIODS`，決定 [6905102853](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6905102853)）：

| 期間 | 市場 | 代號 |
|---|---|---|
| 2013-01～2024-09 | 上市 | 01～06、08～12、14～18、20～31、35～38（32 個） |
| 2013-01～2013-12 | 上櫃 | 02～06、10、11、14～18、20～31（24 個） |
| 2014-01～2016-08 | 上櫃 | 加 32 |
| 2016-09～2018-02 | 上櫃 | 再加 33 |
| 2018-03～2022-06 | 上櫃 | 再加 34 |
| 2022-07～2023-06 | 上櫃 | 去掉 11 |
| 2023-07～2024-09 | 上櫃 | 去掉 18、34，加 35～38 |

- 怎麼來的：2013-01-31、2023-06-30、2024-09-30 三天全掃，再用 `bisect` 找上櫃 32、33、34 的起始月與 11 的結束月（[6904942765](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6904942765)、[6905069704](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6905069704)）。
- **二分的前提**：代號在出現之後一直存在、消失後不再出現。三天全掃與二分的每一步都沒有矛盾；上市的分類是回溯的，不二分。
- 上櫃 18、34 的結束與 35～38 的起始，照官方 2023-07-03 改代號放在 2023-06／2023-07 之間，沒有另外二分：2023-06 的 18、34 或 2023-07 的 35～38 沒有列，`build` 就會失敗。
- 上市 19 綜合、上櫃 08 玻璃陶瓷不抓：三天全掃加 2013～2024 每年 12 月（2024 用 9 月）都是 0 列。

**T 日用哪一份**：`snapshot_date ≤ T` 的最新一份（`industry_members.members_on`）。D 的收盤行情在 D 收盤後就公開，所以 T＝D 可以用。研究工具的 T 都是交易日的收盤後。

**限制**：
- **上市的分類是回溯的**（#779 [6904648128](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6904648128)、決定 [6904679034](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6904679034)）：
  - `MI_INDEX?type=` 在舊日子也用每檔股票現在（或下市前最後）的分類。2013-01-31 與 2023-06-30 都有的上市股票 736 檔，分類不同的 0 檔；2013-01-31 的 35～38 已有 18 檔，例如 9904 寶成、9921 巨大在 37 運動休閒，當時它們是「其他」。
  - 只有 35～38 標了 `retroactive_category`。其他改過分類的上市股，這份資料看不出來：同樣比，上櫃 547 檔裡有 65 檔改過，上市實際上應該也有。
  - 名單本身是當時的（含之後下市的，例如 2475 華映），只有類別是回溯的。
  - 上市當時分類的來源不在 #779 找，由 M1、M2 的研究工具單決定只用上櫃、接受回溯，還是先補對照。
- 一個月一份：月中改分類、新上市的股票，要到月底那一份才反映。新上市的股票在第一份快照前沒有族群，不能被選，但照樣在母體裡。
- 2023-07 以後上櫃 18、34 不抓，看不出它們之後還有沒有列，只在 2024-09-30 全掃確認過是 0 列。19、08 同理，只有檢查過的日子確定是 0 列。
- 代號重用：表只存代號，不存 `instrument_id`。研究工具在 T 日對到「代號相同、T 日有日線」的標的。[日線排除清單](#研究工具的日線排除清單)裡的舊公司那段沒有日線，所以對不到。
- 普通股是否都落在某個產業：產生時以研究 DB 已存的全市場行情（TWSE `ALLBUT0999`、TPEx `dailyQuotes`）核對。manifest 的 `completeness` 逐日記原因並分開計數：`checked`（核對過，`missing` 是不在任何產業的普通股）、`no_stored_answer`（研究 DB 沒有那一天的全市場行情）、`raw_missing`（有列但檔案找不到或 sha256 不符）。這也是唯一能看出「代號期間外其實有列」的檢查。

**檔案**：在研究 volume 的 `/data/research/industry_members/`。M1、M2 與 C1 的研究工具讀 `/data/research/industry_members/industry_members_v1.json`。
- 研究工具 [`tools/research/mainstream_research.py`](../../tools/research/mainstream_research.py)（#813）與 [`tools/research/round4_research.py`](../../tools/research/round4_research.py)（#878，C1）照研究工具的跑法把研究 volume 掛在 `/research`，所以預設讀 DB 旁的 `/research/research/industry_members/industry_members_v1.json`。對副本跑 `--coverage-only` 時，副本旁沒有這個目錄，研究 volume 另外唯讀掛載，用 `--members` 指到主檔。主檔的 sha256 寫死在工具裡（`MEMBERS_SHA256`，就是下面那一個），不同就拒絕。
- 2026-11-16 由統籌從產生它的 `task-779_members` volume 整包複製（8,317 個檔、92 MB，#779 決定 [6911923892](https://github.com/YiCheng0608/stock-lab/issues/779#issuecomment-6911923892)）。`task-779_members` 在 #779 結案時刪除。
- 主檔 sha256 `2a7e0bf4b36425896ba77cd253b936a430669d1e5754e71f50a72661ae651827`，manifest sha256 `03882bce1bfe0da71091fae37448a1bef06dd46869448bd94c75aa52a5dfdb03`（commit `0c8d1710`）。
- `industry_members_v1.json`：主檔。內容排好序，同一份 raw 重跑位元組相同。
- `industry_members_v1.manifest.json`：命令、commit、定義與其雜湊、每個回應的路徑與 sha256、每年列數、完整性檢查。
- `raw/<exchange>/<YYYYMMDD>/<代號>.json`：原始回應的位元組。
- `failed/<exchange>/<YYYYMMDD>/<代號>.<n>.body`：失敗回應的本文（有本文才存，第 n 次失敗），只用來判讀，`build` 不讀。
- `requests.jsonl`：每個請求的網址、狀態碼、sha256 與時間；失敗的列另有 `error` 與 `body`。
- `logs/`：#779 各次 `sweep`、`bisect`、`fetch` 的輸出，只用來判讀。

**怎麼重建**：
- 只從 raw 重建，不發請求。不要直接拿研究 volume 裡的那份當 `--out`：先整包複製到一個新的暫存 volume，再對它 `build`，最後比對主檔 sha256。

  ```bash
  docker volume create <暫存 volume>
  docker run --rm --network none -u 0 -v stock-lab-research:/data:ro -v <暫存 volume>:/out \
    --entrypoint sh stock-lab-backend:<tag> \
    -c 'cp -a /data/research/industry_members/. /out/ && chown -R 1000:1000 /out'
  docker run --rm --network none -v <暫存 volume>:/out \
    -v stock-lab-research:/data:ro -e STOCK_DATA_DIR=/data \
    -v stock-lab_stock-data:/prod:ro -e STOCK_STORED_RAW_DIR=/prod/raw \
    -v "$PWD:/w:ro" -w /w --entrypoint python stock-lab-backend:<tag> \
    tools/research/industry_members.py build --start 2013-01 --end 2024-09 --out /out \
    --research-db /data/stock.db
  docker run --rm --network none -v <暫存 volume>:/out:ro -v stock-lab-research:/data:ro \
    --entrypoint sha256sum stock-lab-backend:<tag> \
    /out/industry_members_v1.json /data/research/industry_members/industry_members_v1.json
  ```

  - 2026-11-16 照這組命令跑過一次（`stock-lab-backend:v1.2.57`、commit `0c8d1710`，`build` 10 秒），重建的主檔與 manifest 都和研究 volume 裡的那份逐位元組相同。manifest 記 commit，要它也相同就加 `-e STOCK_RESEARCH_COMMIT=<commit>`；主檔不受影響。
  - 研究 volume 要掛在 `/data`：研究 DB 的 `raw_payloads.payload_path` 是容器內寫的 `/data/raw/...`，掛在別處就一個檔案都找不到（PR #785 review [6905527404](https://github.com/YiCheng0608/stock-lab/pull/785#issuecomment-6905527404)），和 `tools/audit/raw_files.py` 的慣例一樣。
  - 種子列（id 很小的那些）是 Windows 舊路徑，`app.raw_paths.payload_file` 對到 `STOCK_STORED_RAW_DIR`；它們的檔案在正式 volume，所以唯讀另掛 `/prod`。不核對它們就拿掉這一行，那些日子會記成 `raw_missing`。
  - 有 `raw_missing` 的日子時，`build` 不寫任何檔案、以 1 結束；確定要寫才加 `--allow-raw-missing`。

- 重新抓：
  - 用 `fetch --start 2013-01 --end 2024-09 --out /out`，在 `docker run -d` 的容器裡跑；`/out` 同樣是新的暫存 volume，不要掛研究 volume 寫入。
  - 每個 host 間隔 ≥ 5 秒，兩個 host 並行。
  - 台北 20:30～23:30、08:00～09:00 不發。
  - 第一次被擋（封鎖頁、`查詢過於頻繁`、HTTP 403／429、連線被拒）就停下；同一個 host 連續 3 次失敗（其他非 200、空回應、不是 JSON、「網站維護中」）也停下。都是 exit 2，不自己重試。摘要的 `stopped` 是停下原因那個 host 的訊息（例如 `TPEx: blocked: …`），另一個 host 因此跟著停時，它的 `TWSE: stopped` 列在 `followed`。
  - `fetch` 對期間列出的代號回 0 列或沒有資料，也算失敗（`sweep`、`bisect` 不算）。
  - 失敗的回應本文存在 `failed/`，`requests.jsonl` 那一列記本文路徑。
  - 已存的 raw 不重抓，重跑就是續跑。
  - 各時期的代號清單是先用 `sweep`（指定月份全掃）與 `bisect`（找出代號開始或結束的月份）確認的。

### 2024-10 以後的成員表（#1874）

`industry_members.py` 的期間進了已登記各輪的 `definitions_sha256`，不能改。2024-10～2026-10 由 [`tools/research/industry_members_later.py`](../../tools/research/industry_members_later.py) 另存成 `industry_members_later_v1.json` 與它的 manifest，`industry_members_v1.json`、它的 manifest 與 raw 都不動（[#1874 決定 8038192768](https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-8038192768)）。

- 請求、間隔、時段、第一次被拒就停、回應檢查與完整性核對都直接呼叫 `industry_members.py`；期間表（`PERIODS`）放在新工具裡。
- 先確認代號再抓，三步的 `--out` 用同一個新目錄，已存的回應不重抓：

  ```bash
  python tools/research/industry_members.py sweep --months 2026-10 --out /out
  python tools/research/industry_members_later.py fetch --out /out
  python tools/research/industry_members_later.py build --out /out --research-db /data/stock.db
  ```

  2026-10 有代號和 2024-09 不同時，先用 `industry_members.py bisect` 找起訖月，改 `PERIODS` 再抓。
- **放在哪裡**：研究 volume 的 `/data/research/industry_members/`，和主檔同一層（2026-12-25 放入，[#1874 承諾 8045878629](https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-8045878629)）：
  - `industry_members_later_v1.json`：sha256 `c26a72ec4955587df657f56f57321810a9784750d80e9b7ec9ddee1e3a4aa1a2`（5,875,379 bytes），`loss_attribution.MEMBERS_LATER_SHA256` 釘的就是它。
  - `industry_members_later_v1.manifest.json`：sha256 `22809cd0f98dfac9f5df0aee7fd252f215215ad2cec94d638a8cf52768416d04`（commit `29cc4a67`）。
  - `industry_members_later_v1/`：這份表自己的 `raw/`（1,516 檔）、`failed/`、`requests.jsonl`。不和主檔的 `raw/`、`requests.jsonl` 放一起。
- **內容**：每月最後一個交易日，2024-10-30～2026-10-30 共 25 個月、48,689 列。上市 1,051 → 1,115 檔、上櫃 831 → 894 檔。每天上市 32 個、上櫃 28 個代號，2026-10-30 全掃的結果和 2024-09 相同。
- **核對過**：50 個交易所日和研究 DB 當天的全市場行情比，沒有一檔普通股缺產業，`raw_missing` 0。2024-09-30 與 2024-10-30 都有的 1,875 檔，分類全部相同。
- **怎麼重建**：同上面主檔的[兩個 volume 做法](#官方產業的逐月成員表)，換成把 `industry_members_later_v1/` 底下的檔複製到新的 `/out`，再跑上面的 `build`，不發請求。`build` 經 `read_db.connect` 讀研究 DB，`:ro` 掛載、旁邊沒有 `-shm` 也能跑。
- 欄位和主檔相同，`mainstream_research.read_members` 可以直接讀。只有 `loss_attribution` 用它，其他工具的已用段照舊用 2024-09-30 那一份。
- 限制同主檔：上市是現在（或下市前最後）的分類回填，上櫃是當時的分類。

## 股價淨值比與發行股數（#1075）

研究 DB 每天的股價淨值比、本益比、殖利率（`valuation_daily`）與發行股數（`shares_outstanding_daily`），價值與規模兩類特徵的資料；市值由研究工具以當天收盤 × 發行股數算，不另存。端點、欄位與可得時點見 [DATA_SOURCES](../DATA_SOURCES.md#股價淨值比與發行股數)，來源歸類見 [#1074 決定](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205622705)。正式 DB 的 `valuation_daily` 從 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起由 daily 每天寫（同端點、同 `source`，見 [DATA_SOURCES 官方來源](../DATA_SOURCES.md#官方來源)），`shares_outstanding_daily` 仍是 0041 建的空表。

**四個 feed**（[`worker.valuation_backfill`](../../backend/worker/valuation_backfill.py)，`--feed` 可只跑其中幾個；#1121 起同一個命令另有外資持股的兩個 feed，見[外資持股](#外資持股1121)，#1134 再加第七個 `tpex50-daily`，見[富櫃50 每日成分股](#富櫃50-每日成分股1134)，不加 `--feed` 是七個都跑）：

| feed | 來源 | 寫入 | `source` | 第一天 | 請求 |
| --- | --- | --- | --- | --- | --- |
| `twse-pb` | TWSE `BWIBBU_d` | `valuation_daily` | `twse_bwibbu_d` | 2005-09-02 | 每個交易日 1 個 |
| `twse-shares` | TWSE `MI_QFIIS` 的發行股數 | `shares_outstanding_daily` | `twse_mi_qfiis` | 2004-02-11 | 每個交易日 1 個 |
| `tpex-pb` | TPEx `peQryDate` | `valuation_daily` | `tpex_pe_qry_date` | 2007-01-02（上櫃日線 2007-04-23 起，所以實際從這天） | 每個交易日 1 個 |
| `tpex-shares` | 已存的上櫃行情表的發行股數：當天上櫃日線引用的那份 capture（`dailyQuotes` 的主表「上櫃股票行情」與「管理股票」表，或 OpenAPI `tpex_mainboard_daily_close_quotes` 的 `Capitals`） | `shares_outstanding_daily` | `tpex_daily_quotes`／`tpex_daily_close_quotes` | 2007-04-23 | 0 |

- **交易日**：研究 DB 該交易所有股票、`ipo` 或 ETF 日線的日子；早於 feed 第一天的不請求，計入輸出的 `not_published`。
- **標的**：只寫當天有日線的標的；官方表有、研究 DB 當天沒有日線的代號不建標的，計入 `unmatched`（和 `STOCK_HISTORY_CREATE_UNMATCHED` 一樣，標的只由日線建）。當天有日線、官方表沒有列的計入 `no_row`。
- **逐日 manifest**：每個 feed 每個交易日一列 `ingestion_runs`（`run_type=valuation_backfill_day`、`request_key=valuation_backfill:<feed>:<日期>`、`metadata_json` 記 raw id 與計數），一天一個 commit。`success` 的日子重跑不再請求（`done_before`）；`failed` 的日子重跑會再請求。`--reapply` 完全不送請求：有已存 raw 的日子（成功的，和回應讀不懂而失敗的）改讀 raw 重寫，沒有差異時 `changed 0`；沒有回應的日子留給一般模式（`not_answered`）。修好 parser 之後先跑 `--reapply`，再跑一次一般模式。
- **整天失敗、不猜**：欄名不是已知的版面（上市 2017-04-12 前 5 欄、之後 8 欄；上櫃有沒有「財報年/季」；`MI_QFIIS` 的「外資」與「外資及陸資」兩版）、回應日期（上櫃另比表內民國日期）不是請求日、`total`／`totalCount` 和列數不符、表是空的、某格不是數字，都整天記失敗，那天不寫任何列；回應原文照樣存 raw，`metadata_json.raw_payload_id` 指向它。`-`、`--`、`N/A`、文字 `null`、空白寫成 NULL，發行股數 0 也是 NULL，不補零。上櫃 2021-07-26 起 6840 東研信超的本益比、淨值比寫成文字 `null`（其他列沒值時寫 `N/A`），第一次回補因此有 205 天記失敗，修好後以 `--reapply` 補回。財報年/季存成 `2018Q1`（上市 `107/1`、上櫃 `115Q3` 換成西元）。
- **請求規則**：同一 host 間隔至少 3.5 秒（`REQUEST_INTERVAL_SECONDS`）；台北 21:15～23:30 不送，程序等到 23:30 再接著送（研究 volume 自己的維護模式，正式 daily 不受影響）；同一 host 連續 5 個請求失敗就停（`aborted`，`partial`；另一個 host 照常回應也一樣）。只在有 `research-db.json` 的 DB 跑，否則 `refused`、exit 2；持有維護模式。
- **種子列的 raw**：2024-09-30 以後的上櫃日線是正式 DB 帶來的種子列，引用的 raw 檔只在正式 volume（[建研究 DB](#建研究-db)）。`--fallback-raw-dir /prod/raw` 讓 `tpex-shares` 在本 volume 找不到完整的檔時，到那裡的同一相對路徑找，SHA-256 相符才用。種子列有兩種路徑：`/data/raw/…`，以及 Docker 切換前的舊 Windows 路徑（`C:\Users\YiCheng\stock-lab-data\raw\…`，照 `app.raw_paths.legacy_relative` 換成相對路徑），兩種都認。

**跑法**（2026-11-27，研究 DB 日線截止 2026-11-13；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1075 的 backend image；R 同「跑一批」
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 在 0033 時約 97 分鐘；研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-valuation "${R[@]}" -v stock-lab_stock-data:/prod:ro "$IMG" \
  sh -c 'python -B -m worker.cli valuation backfill --start 2004-02-11 --end 2026-11-13 --feed twse-pb --feed twse-shares --feed tpex-pb --feed tpex-shares --fallback-raw-dir /prod/raw > /data/logs/valuation.json 2> /data/logs/valuation.err; echo $? > /data/logs/valuation.exit'
# 有失敗日時：先 --reapply（0 個請求）讀已存的 raw，再不加 --reapply 跑一次，只重問其餘失敗日
```

上市兩個端點在同一 host，一個程序依日期交錯送（上市淨值比、上市股數、上櫃淨值比），不要另開第二個容器：程序之間不共用間隔，而且第二個維護模式會被拒（exit 75）。

**實測**（2026-11-27～28，研究 DB 日線截止 2026-11-13，[#1075](https://github.com/YiCheng0608/stock-lab/issues/1075)）：

- **init-db**：研究 DB 從 `0033_mainstream_lists` 升到 `0041_valuation_shares`，08:18～09:55（97 分鐘，含兩次整庫檢查）。
- **主回補**：09:56～23:57（14 小時，含 21:15～23:30 的等待），15,622 個請求（`BWIBBU_d` 5,212、`MI_QFIIS` 5,602、`peQryDate` 4,808）。每個交易日 7～9 秒，幾乎都是等官方回應（每個請求 1.4～5 秒，偶爾 21 秒）；寫入每天不到 0.1 秒。上市兩個 feed 沒有失敗日。
- **失敗日與補法**：上櫃淨值比 210 天、上櫃股數 505 天。
  - 205 天是上櫃的文字 `null`（見上）；505 天是種子列的舊 Windows 路徑；另有上櫃「管理股票」表（全額交割股）的 6,965 列，第一次只讀主表沒有寫到（[DATA_SOURCES](../DATA_SOURCES.md#股價淨值比與發行股數)）。修好後各以 `--reapply` 補回（0 個請求，上櫃兩個 feed 12 分鐘、上櫃股數 7.5 分鐘）。
  - 其餘 5 天（2013-07-05 連線重試用完、2013-09-04～09-09 回「很抱歉，沒有符合條件的資料!」）以一般模式重問，5 個請求都拿到表：這兩種都是暫時性的。
  - 最後一般模式重跑：0 個請求、`changed 0`，四個 feed 每個交易日都是 `success`。
- **列數與大小**：`valuation_daily` 7,762,354 列（`twse_bwibbu_d` 4,464,390、`tpex_pe_qry_date` 3,297,964），`shares_outstanding_daily` 8,650,335 列（`twse_mi_qfiis` 5,160,970、`tpex_daily_quotes` 3,486,398、`tpex_daily_close_quotes` 2,967）。研究 DB 17.9 GB → 20.8 GB；raw 約多 1.1 GB。
- **覆蓋**（每年 7 月第一個交易日，研究 DB 當天有日線的普通股；之後下市＝現在 `status=delisted`）：

  每格是有淨值比（非空）的比例，括號裡是當天有日線的檔數；「上市」「上櫃」是現存或轉板的，最後一欄是四組裡發行股數非空比例最低的那組。讀回的 SQL 是每天對 `market_bars` join `instruments`（`instrument_type in ('stock','ipo')`、4 位數、不以 0 或 91 開頭），再各以 `(instrument_id, trading_date)` 查兩張表。

  | 日 | 上市 | 上市之後下市 | 上櫃 | 上櫃之後下市 | 發行股數 |
  | --- | --- | --- | --- | --- | --- |
  | 2004-07-01 | 0.0%（562） | 0.0%（105） | — | — | 100.0% |
  | 2005-07-01 | 0.0%（591） | 0.0%（100） | — | — | 100.0% |
  | 2006-07-03 | 99.7%（596） | 89.3%（84） | — | — | 100.0% |
  | 2007-07-02 | 100.0%（602） | 100.0%（71） | 100.0%（449） | 92.4%（79） | 100.0% |
  | 2008-07-01 | 100.0%（632） | 100.0%（67） | 100.0%（460） | 92.9%（70） | 100.0% |
  | 2009-07-01 | 100.0%（653） | 100.0%（70） | 100.0%（467） | 98.3%（60） | 100.0% |
  | 2010-07-01 | 100.0%（670） | 98.5%（66） | 100.0%（482） | 96.7%（61） | 100.0% |
  | 2011-07-01 | 100.0%（699） | 100.0%（62） | 100.0%（506） | 95.6%（68） | 100.0% |
  | 2012-07-02 | 100.0%（725） | 100.0%（66） | 100.0%（525） | 97.1%（68） | 100.0% |
  | 2013-07-01 | 100.0%（746） | 100.0%（64） | 100.0%（556） | 98.4%（61） | 100.0% |
  | 2014-07-01 | 100.0%（780） | 100.0%（64） | 99.8%（588） | 98.5%（68） | 100.0% |
  | 2015-07-01 | 100.0%（793） | 100.0%（62） | 100.0%（610） | 98.5%（65） | 100.0% |
  | 2016-07-01 | 100.0%（820） | 100.0%（54） | 99.8%（634） | 100.0%（63） | 100.0% |
  | 2017-07-03 | 100.0%（844） | 100.0%（50） | 99.8%（662） | 98.4%（61） | 100.0% |
  | 2018-07-02 | 99.9%（863） | 100.0%（44） | 100.0%（675） | 100.0%（50） | 100.0% |
  | 2019-07-01 | 100.0%（889） | 100.0%（35） | 100.0%（711） | 100.0%（44） | 100.0% |
  | 2020-07-01 | 100.0%（909） | 100.0%（31） | 99.9%（730） | 96.9%（32） | 100.0% |
  | 2021-07-01 | 100.0%（924） | 100.0%（23） | 100.0%（748） | 100.0%（30） | 100.0% |
  | 2022-07-01 | 100.0%（949） | 100.0%（15） | 100.0%（763） | 100.0%（24） | 100.0% |
  | 2023-07-03 | 100.0%（966） | 100.0%（10） | 100.0%（785） | 100.0%（19） | 100.0% |
  | 2024-07-01 | 100.0%（1006） | 100.0%（7） | 100.0%（805） | 100.0%（12） | 100.0% |
  | 2025-07-01 | 100.0%（1039） | 100.0%（6） | 100.0%（820） | 100.0%（7） | 100.0% |
  | 2026-07-01 | 100.0%（1075） | 100.0%（1） | 100.0%（874） | 100.0%（3） | 100.0% |

  - 上市 2004、2005 年沒有淨值比是來源的起點；2006-07-03 有 11 檔有日線、但 `BWIBBU_d` 當天的表沒有列（2343 精業、2487 友立資、3012 廣輝、之後轉上櫃的 2410 鼎大與 1807 羅馬等，幾乎都是之後下市或轉板），2007 年起上市每年 100%（2010 年之後下市 1 檔、2018 年現存 1 檔是 `-`）。
  - 上櫃之後下市的缺口是 `N/A`（2008 年 5 檔）與少數沒有列的（例如 2007 年 6287 元隆），照缺值留空。
- **逐欄核對**（研究 DB 的列對 #1074 另外抓的回應原文，`~/stock-lab-data/evidence/1074/raw/`）：上市 1101 台泥 2018-07-02（淨值比 1.19、本益比 18.28、殖利率 5.97、財報年/季 `107/1`→`2018Q1`、發行股數 4,246,509,010）、之後下市的上市 1507 永大 2013-07-01（2.58、15.33、3.79、舊版面沒有財報年/季、410,820,000）、之後下市的上櫃 3068 美磊 2008-07-01（1.54、7.58、8.30；發行股數 73,139,358 對研究 DB 的 `dailyQuotes` 原文），全部相符。
- **整庫檢查**：補完後 `PRAGMA integrity_check` 是 `ok`（2,160 秒），`PRAGMA foreign_key_check` 沒有列（480 秒）。

**已知限制**（[#1074 決定](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205622705)第 5、6 點）：

- **上市 2005-09-02 以前沒有淨值比**：`BWIBBU_d` 從這天起；2004-02-11～2005-09-01 只有發行股數。研究工具從 2005-09-02 起才用淨值比。
- **上櫃舊年份的分母會落後**：TPEx 沒有寫每股淨值用哪一期；實測 2010 年半年報到 09-01 以後才換期，Q3 看起來沒有換進去（[#1074 回報](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205579479)）。是落後、不是偷看，但舊年份的淨值比可能用到晚一季以上的淨值。
- **財報重編不回溯**：兩個端點存的是當天公布的值（TWSE 說明「不作回溯計算」），和研究 DB 季報存「最新數值」的口徑相反。
- **TDR 沒有淨值比**：91 開頭的存託憑證在 `BWIBBU_d` 沒有列；研究的普通股母體本來就排除它們。
- **N/A 留空**：上櫃的 `N/A`（集中在之後下市的公司，推測是淨值為負或財報不全）與上市的 `-` 都是 NULL，研究時另計，不當成 0。

## 借券賣出與當沖（#1089）

研究 DB 的兩張表（[#1085 決定](https://github.com/YiCheng0608/stock-lab/issues/1085#issuecomment-7208519530)）；正式 DB 從 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起也由 daily 每天寫（同端點、同 `source`，見 [DATA_SOURCES 官方來源](../DATA_SOURCES.md#官方來源)）。來源事實（欄位、單位、口徑、最早可得）在 [DATA_SOURCES「借券賣出與當沖」](../DATA_SOURCES.md#借券賣出與當沖)。

| 表 | 欄位 | 來源（`source`） | 起日 |
| --- | --- | --- | --- |
| `securities_lending_daily` | `sbl_sell_shares`（當日賣出）、`sbl_return_shares`（當日還券）、`sbl_balance_shares`（當日餘額）、`note`（備註符號），股 | 上市 `twse_twt93u`（TWSE `TWT93U`）、上櫃 `tpex_sbl`（TPEx `margin/sbl`） | 上市 2005-07-01、上櫃 2012-10-02 |
| `day_trade_daily` | `day_trade_shares`（當沖成交股數）、`day_trade_buy_value`／`day_trade_sell_value`（元）、`sell_first_suspended`（暫停現股賣出後現款買進當沖註記） | 上市 `twse_twtb4u`（TWSE `TWTB4U`）、上櫃 `tpex_intraday_stat`（TPEx `intraday/stat`） | 兩市 2014-01-06 |

每列有 `data_as_of`（交易日）、`raw_payload_id`、`collected_at`；一列一個來源，上市、上櫃不混。

**跑法**：照[跑一批](#跑一批)的 `R` 與 `IMG`（含 #1089 的 image），先 `init-db` 升到含兩張表的 revision，再以 `docker run -d` 跑（研究 DB 已在 head 時不跑 `init-db`，見[回補怎麼跑](#回補怎麼跑)）：

```bash
MSYS_NO_PATHCONV=1 docker run --rm "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
MSYS_NO_PATHCONV=1 docker run -d --name research-sbl-daytrade "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli sbl-daytrade backfill --start 2005-07-01 --end <研究 DB 日線的終點> > /data/logs/sbl-daytrade.json 2> /data/logs/sbl-daytrade.err'
# 進度：每個 feed 與交易日一筆 manifest
MSYS_NO_PATHCONV=1 docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \
  python -B tools/research/read_db.py --sql - <<'SQL'
select source, status, count(*), max(run_date) from ingestion_runs where run_type='sbl_daytrade_backfill_day' group by 1, 2;
SQL
```

- **只在研究 DB**：`research-db.json` 不是研究標記就 `refused`、exit 2；起跑時持有維護模式（另一個批次持有時 exit 75）。
- **交易日**：研究 DB 該市場有 stock／ipo／ETF 日線的日子；早於各 feed 起日的日子不請求（輸出的 `not_published`）。還沒定版的日子也不請求（`not_final`）：借券是當天（TWT93U 22:30 才第二次更新），當沖要研究 DB 已有之後 3 個交易日的日線、或已過 14 個日曆天（T+2 才定版）；之後跟著日線終點重跑就會補上。只寫當天有日線的標的；官方表有、研究 DB 沒有日線的代號不建標的，只計 `unmatched`（同 `STOCK_HISTORY_CREATE_UNMATCHED` 只由日線建標的）。
- **請求**：每 host 間隔 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘等待（`quiet_wait_seconds`）；連續 5 個請求失敗就停（`aborted`）。上市兩個端點和其他上市回補（#1075 的 `BWIBBU_d`、`MI_QFIIS` 等）同一個 host，不要同時跑，開跑前看 `docker ps`。只跑一個市場用 `--feed`（可重複）。
- **接續與冪等**：每個 feed 與交易日一筆 `run_type=sbl_daytrade_backfill_day` 的 manifest（`request_key` `sbl_daytrade_backfill:<feed>:<日>`），一個 commit。已成功的日子不再請求；失敗的日子下次重跑時，先重讀當時存下的回應（`reread`），讀得過就不再請求，讀不過或沒存到才再請求。`--reapply` 讓已成功的日子不請求、改讀已存的 raw 重寫，沒有差異時 `changed 0`；沒跑過或失敗的日子照上面的規則。
- **失敗的日子**：版面（全部欄名，依序）不是已知的、數值讀不懂或是負數、回報日期不是那天、列數和回應寫的不同、代號空白（TWT93U 2012-03-16 起最後一列的「合計」除外：`total` 含它，核對後略過）、表是空的，整天失敗、不寫任何列，不猜欄位；回應原文仍存 raw，manifest 的 `metadata_json.raw_payload_id` 指向它。同一個 feed 連續 5 個交易日讀不懂（`LAYOUT_STOP_AFTER`）就停那個 feed（輸出的 `stopped` 寫第一天與訊息，`partial`），剩下的日子不請求：多半是官方改版，先看 raw 再改 parser。

**實測**（2026-11-29，[AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7251030477)）：研究 DB 日線到 2026-11-13，四個 feed 共 14,974 個交易日全部 `success`、0 失敗日；同命令重跑 `requests 0`、`changed 0`。`stock.db` 20.96 → 22.88 GB，raw 約 +1 GB。跑完 `integrity_check` ok、`foreign_key_check` 沒有列。

- **耗時**：約 10 小時（02:44～12:59，中間因磁碟不到 5 GiB 停了 18 分鐘），每 host 間隔 3.5 秒加安靜時段的等待。
- **逐列核對**：2008-07-01、2014-07-01、2020-07-01，四個 feed 至少各一天（含 TWT93U 新舊版面），以另外抓的官方回應（#1085 的 raw）依位置自行解析、以代號逐欄比，8 組都是 0 列不同；官方有、研究 DB 沒有的代號全部是那天的 `unmatched`（研究 DB 當天沒有日線，例如 TDR、已轉板的代號）。

每個 feed 每年（請求＝交易日數；列＝寫入的列；unmatched＝官方表有、研究 DB 當天沒有日線的代號，只計數不建標的）：

| 年 | twse-sbl 請求／列／失敗日／unmatched | tpex-sbl 請求／列／失敗日／unmatched | twse-daytrade 請求／列／失敗日／unmatched | tpex-daytrade 請求／列／失敗日／unmatched |
| --- | --- | --- | --- | --- |
| 2005 | 127／84,523／0／800 | — | — | — |
| 2006 | 248／163,745／0／1,013 | — | — | — |
| 2007 | 247／160,711／0／835 | — | — | — |
| 2008 | 249／169,310／0／1,473 | — | — | — |
| 2009 | 251／177,286／0／1,042 | — | — | — |
| 2010 | 251／184,478／0／1,878 | — | — | — |
| 2011 | 247／188,398／0／3,933 | — | — | — |
| 2012 | 250／199,735／0／5,301 | 64／31,734／0／390 | — | — |
| 2013 | 246／202,518／0／4,849 | 246／132,752／0／2,060 | — | — |
| 2014 | 248／210,957／0／4,422 | 248／145,177／0／2,373 | 246／36,829／0／8 | 246／12,193／0／18 |
| 2015 | 244／214,931／0／4,161 | 244／146,672／0／2,926 | 244／53,275／0／162 | 244／25,702／0／0 |
| 2016 | 244／222,756／0／3,999 | 244／149,008／0／3,225 | 244／193,930／0／1,660 | 244／120,875／0／1,470 |
| 2017 | 246／237,548／0／3,879 | 246／155,254／0／2,470 | 246／220,285／0／1,845 | 246／136,892／0／1,514 |
| 2018 | 247／247,234／0／4,090 | 247／160,691／0／3,212 | 247／229,433／0／1,968 | 247／141,492／0／1,919 |
| 2019 | 242／250,520／0／3,754 | 242／172,353／0／3,095 | 242／232,491／0／2,037 | 242／152,579／0／1,849 |
| 2020 | 245／258,133／0／2,692 | 245／183,974／0／3,169 | 245／235,495／0／1,310 | 245／161,311／0／1,405 |
| 2021 | 244／260,011／0／2,295 | 244／188,663／0／2,380 | 244／241,029／0／1,340 | 244／166,806／0／1,127 |
| 2022 | 246／268,323／0／1,673 | 246／190,888／0／3,158 | 246／251,985／0／703 | 246／172,324／0／1,728 |
| 2023 | 239／266,923／0／1,183 | 239／189,513／0／2,465 | 239／250,947／0／441 | 239／170,527／0／1,098 |
| 2024 | 242／279,412／0／1,098 | 242／196,605／0／1,503 | 242／262,407／0／459 | 242／177,553／0／587 |
| 2025 | 243／293,530／0／1,300 | 243／204,657／0／2,609 | 243／274,989／0／777 | 243／185,232／0／1,553 |
| 2026 | 208／265,083／0／1,202 | 208／188,378／0／2,288 | 208／248,892／0／653 | 208／169,487／0／1,324 |
| 合計 | 5,254／4,806,065／0／56,872 | 3,448／2,436,319／0／37,323 | 3,136／2,731,987／0／13,363 | 3,136／1,792,973／0／15,592 |

**覆蓋**（每年 7 月第一個交易日；每格是當天有日線的普通股（stock／ipo、4 位數、不以 0 或 91 開頭）裡有該表列的比例，括號是有日線的檔數；「之後下市」是現在 `status=delisted` 的；「—」是早於該來源的第一天）：

| 日 | 上市 借券列 | 上市之後下市 借券列 | 上櫃 借券列 | 上櫃之後下市 借券列 | 上市 當沖列 | 上市之後下市 當沖列 | 上櫃 當沖列 | 上櫃之後下市 當沖列 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2005-07-01 | 97.0%（591） | 94.0%（100） | — | — | — | — | — | — |
| 2006-07-03 | 97.0%（596） | 94.0%（84） | — | — | — | — | — | — |
| 2007-07-02 | 95.8%（602） | 94.4%（71） | — | — | — | — | — | — |
| 2008-07-01 | 96.8%（632） | 89.6%（67） | — | — | — | — | — | — |
| 2009-07-01 | 96.2%（653） | 91.4%（70） | — | — | — | — | — | — |
| 2010-07-01 | 97.6%（670） | 95.5%（66） | — | — | — | — | — | — |
| 2011-07-01 | 97.9%（699） | 95.2%（62） | — | — | — | — | — | — |
| 2012-07-02 | 98.5%（725） | 93.9%（66） | — | — | — | — | — | — |
| 2013-07-01 | 98.8%（746） | 98.4%（64） | 87.9%（556） | 85.2%（61） | — | — | — | — |
| 2014-07-01 | 99.0%（780） | 98.4%（64） | 89.6%（588） | 88.2%（68） | 17.6%（780） | 20.3%（64） | 6.8%（588） | 13.2%（68） |
| 2015-07-01 | 99.4%（793） | 96.8%（62） | 89.8%（610） | 84.6%（65） | 28.5%（793） | 29.0%（62） | 22.1%（610） | 23.1%（65） |
| 2016-07-01 | 98.5%（820） | 98.1%（54） | 88.5%（634） | 79.4%（63） | 91.7%（820） | 85.2%（54） | 76.3%（634） | 65.1%（63） |
| 2017-07-03 | 98.8%（844） | 98.0%（50） | 87.9%（662） | 80.3%（61） | 91.7%（844） | 82.0%（50） | 78.1%（662） | 63.9%（61） |
| 2018-07-02 | 98.6%（863） | 93.2%（44） | 86.5%（675） | 80.0%（50） | 91.4%（863） | 79.5%（44） | 76.7%（675） | 60.0%（50） |
| 2019-07-01 | 99.0%（889） | 100.0%（35） | 86.4%（711） | 75.0%（44） | 91.5%（889） | 85.7%（35） | 75.8%（711） | 50.0%（44） |
| 2020-07-01 | 99.2%（909） | 100.0%（31） | 86.0%（730） | 78.1%（32） | 89.0%（909） | 80.6%（31） | 73.3%（730） | 50.0%（32） |
| 2021-07-01 | 99.4%（924） | 100.0%（23） | 88.2%（748） | 83.3%（30） | 91.0%（924） | 73.9%（23） | 76.9%（748） | 56.7%（30） |
| 2022-07-01 | 98.7%（949） | 100.0%（15） | 88.1%（763） | 83.3%（24） | 92.8%（949） | 66.7%（15） | 78.8%（763） | 58.3%（24） |
| 2023-07-03 | 99.0%（966） | 100.0%（10） | 89.3%（785） | 89.5%（19） | 91.8%（966） | 70.0%（10） | 78.7%（785） | 57.9%（19） |
| 2024-07-01 | 97.4%（1006） | 100.0%（7） | 89.2%（805） | 75.0%（12） | 90.7%（1006） | 85.7%（7） | 78.4%（805） | 58.3%（12） |
| 2025-07-01 | 97.6%（1039） | 100.0%（6） | 88.4%（820） | 85.7%（7） | 90.7%（1039） | 100.0%（6） | 78.9%（820） | 71.4%（7） |
| 2026-07-01 | 97.5%（1075） | 100.0%（1） | 91.4%（874） | 100.0%（3） | 88.8%（1075） | 100.0%（1） | 78.8%（874） | 100.0%（3） |

- 借券列不到 100% 是因為借券表只列信用交易標的；上櫃的非信用交易股較多。
- 之後下市的股票每年都有列，比例和現存的相近，不是只收倖存股。
- 研究工具兩個特徵每年有值的列數（AC-3，分 7 窗）：`borrowed_sell_surge` 2005～2026 每年 > 0（2005 年從 7 月起、前 20 日暖身，1,794 列），`day_trade_ratio` 2014～2026 每年 > 0（2014、2015 是 49,022、74,247，2016 起每年 30 萬列以上），2005～2013 沒有當沖來源（[AC-3 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7270585552)）。

**限制**：

- **沒有列是無資料，不是 0**：借券表只列信用交易標的，當沖表只列當天的當沖標的；回應沒有的代號不建列（manifest 的 `no_row`）。有列、值是 0 才是當天沒有。空白、`-` 存 NULL。
- **上市借券 2012-03-16 以前**是舊版面（14 欄）：沒有「當日還券」（只有「庫存異動」＝履約＋還券），`sbl_return_shares` 是 NULL；餘額在 2012-03-19 換公式，前後不能接。研究工具只用 `sbl_sell_shares`。
- **上櫃當沖 2014 年**是 5 欄版面，`sell_first_suspended` 是 NULL。
- **當沖的修正**：官方附註寫 T、T+1、T+2 日更新當沖量值、以 T+2 為準。實測 3 個交易日（2026-11-27、11-30、12-01）兩市都是 0 列修正，回補的值和 T 日晚上看得到的相同；只量了這 3 天，T 日 20:20 以前有沒有先出過不同的值沒有量（[DATA_SOURCES「可得時點」](../DATA_SOURCES.md#借券賣出與當沖)、[AC-4 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7386628206)）。
- **稀疏**：2014-01-06～2016 上半年的當沖標的只有試辦的上市 150 檔、上櫃 50 檔；2008～2013 年有借券賣出的檔數很少。
- **研究工具**：`feature_evidence` 第 3 版起，`borrowed_sell_surge` 讀 `sbl_sell_shares`，`day_trade_ratio` 是 `day_trade_shares` ÷ 同日日線成交股數（`evidence_lib.LENDING_DAY_TRADE_FIELDS`，只有 `load_panel` 讀）；每年有值的列數用 `feature_evidence.py --coverage-only --start <窗首> --end <窗尾> --feature borrowed_sell_surge --feature day_trade_ratio` 量，不算報酬（不加 `--start` 起日是探索段的第一天 2024-09-30）。`--coverage-only` 一次讀完 `--start`～`--end`：從 2005 年起一次讀完，在 `--memory 3g` 下載入 250 秒後被 OOM 殺掉（[#1089 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7251740306)）。長區間照[決定 7253523140](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7253523140)的窗分次跑，每窗約 3 年，往前多讀約兩個月（`--start` 是前一年的 11-01），每窗只取完整落在窗內的年。窗首前停牌超過兩個月的股票，窗內前幾天的 `borrowed_sell_surge` 可能比一次讀完少幾列。`load_panel(…, end)` 讀到 `end` 為止，除權息也只到 `end`，價格是 `end` 當天的還原基準，只在同窗內比的特徵不受影響。2026-11-30 在研究 DB 上分 7 窗跑兩個特徵，合計 9 分 20 秒，每窗峰值 RSS 0.47～0.92 GB（[#1089 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7270585552)）。`chip_snapshots` 的 `borrowed_sell`、`day_trade_ratio` 兩欄仍是空值、不動。
## 內部人持股、設質與轉讓申報（#1133）

研究 DB 的董事、監察人、經理人與持股 10% 以上大股東每月的持股（`insider_holdings_monthly`）、設質（`insider_pledges_monthly`），以及逐筆的轉讓事前申報（`insider_transfer_declarations`），讓「內部人賣股」「董監持股設質比率高」這類假設登記得了。端點、欄位、授權與可得時點見 [DATA_SOURCES](../DATA_SOURCES.md#內部人持股設質與轉讓申報)，做法見 [#1129 決定](https://github.com/YiCheng0608/stock-lab/issues/1129#issuecomment-7233121423)。正式 DB 只有 0048 建的空表，不寫入。**姓名只存研究 DB**：不進 Git、不上畫面、不寫進 Issue、PR 與 `pr-assets`，舉例寫代號與身分。

**三個 feed**（[`worker.insider_backfill`](../../backend/worker/insider_backfill.py)，`--feed`、`--market` 可只跑其中幾個；同一個命令另有董監持股不足的 `irb100`、`irb210`，見[下一節](#董監持股不足法定成數1330)）：

| feed | 來源 | 寫入 | `source` | 起點 | 請求 |
| --- | --- | --- | --- | --- | --- |
| `irb110` | `GET https://siis.twse.com.tw/publish/<sii\|otc>/<民國年>IRB110_<MM>.HTM` | `insider_holdings_monthly` | `siis_irb110` | 2003-08 | 每市場每月 1 個 |
| `irb130` | 同上，`IRB130` | `insider_pledges_monthly` | `siis_irb130` | 2003-08 | 每市場每月 1 個 |
| `t56sb21` | `POST https://mopsov.twse.com.tw/mops/web/ajax_t56sb21`，一次一個月（`smonth=emonth=MM`） | `insider_transfer_declarations` | `mops_t56sb21` | 2002-01 | 每市場每月 1 個 |

- **manifest**：每個 feed、市場與月一列 `ingestion_runs`（`run_type=insider_backfill_period`、`request_key=insider_backfill:<feed>:<sii|otc>:<YYYY-MM>`、`metadata_json` 記 raw id、`asked_on` 與計數），一個單位一個 commit。月報 `success` 的月重跑不再請求（`done_before`）。轉讓申報的月要在該月結束後問過一次才算完成：還沒結束的月重跑會再問，那個月的列換成新的回應（以 raw＋列序為鍵，舊列刪掉）。`failed` 的單位重跑會再問；月報的 404 記 `not_published`（還沒產生的月，例如次月 18 日前的上個月），不算失敗、下次再問；`t56sb21` 是查詢端點，404 代表端點變了，記失敗；早於起點的月份不請求，也計 `not_published`。`--reapply` 完全不送請求：有已存 raw 的單位改讀 raw 重寫，沒有差異時 `changed 0`。
- **轉讓申報為什麼分月**（[#1176](https://github.com/YiCheng0608/stock-lab/issues/1176)，#1133 [決定 7273498590](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7273498590)）：#1133 整年一次的查詢在上市的大年份回「資料筆數過多，請縮小查詢範圍」、回沒有表尾的半截表，或連線逾時。#1133 留下的年單位（`…:<YYYY>`）不刪、`--reapply` 也不讀；之後問到的月會把那個月的舊列換掉。
- **raw**：回應原文的位元組以 base64 存進 raw JSON（`content_base64`，另記 method、form、狀態碼），月報存在 `raw/siis/`、轉讓申報 `raw/mops/`。`siis` 檔看 BOM：`FF FE`／`FE FF` 是 UTF-16（2013-07 上櫃兩份），其餘以 cp950 讀（Big5，名稱欄有少數罕用字讀成 U+FFFD，計入 `names_replaced`；代號與數字不受影響）。
- **整份失敗、不猜**：表頭 `[IRB110]`／`[IRB130]` 不是請求的報表、「資料年月」不是請求的月份、沒有「資料日期」、欄名不是已知的版面、某列格數不對或沒有代號、代號重複、某個數字格讀不懂、表是空的，都整份記失敗，那份不寫任何列；回應照樣存 raw。轉讓申報的列數不等於表尾「總計：N筆」、申報日不在請求的月、身分／姓名／轉讓方式空白、期間或「是否申報持股未完成轉讓」讀不懂，也整份失敗；沒有表尾「總計」的半截回應同樣整份失敗。回「無持股轉讓之情形」寫 0 列（`no_transfer`）。回 MOPS 的封鎖頁（「查詢過於頻繁」等 `BLOCK_MARKERS`）就停下 `t56sb21`，輸出的 `blocked` 記原因。
- **官方檔的四種壞版面**（[#1176](https://github.com/YiCheng0608/stock-lab/issues/1176)，#1133 [回報 7273538199](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7273538199) 的 A～D）：先正規化，再照上一點的規則核報表、資料年月、表頭與格數，核不過仍整份失敗。
  - **A 少一個 `<`**：名稱截到欄寬時尾端剩半個 Big5 字，官方檔把它寫成 `?`，蓋掉 `</TD>` 的 `<`（`4107邦特(原?/TD>`），那列少一格。只有每列第一格（名稱格，`<TD>` 之後只有文字、沒有其他標籤）的 `?/TD>` 當成 `</TD>`，其他地方的不改；數字格出現 `?/TD>` 不是截斷的名稱，那列會少一格、整份失敗；修過的列數記在 `metadata_json.repaired_rows`。代號 4107（上櫃 2009-01～2010-01）、1626、5215、8427（上市 2016-03～2017-11）。
  - **B Word 匯出的版面**：`<table class=MsoNormalTable border=1 cellpadding=0 style=…>`，「資 料 年 月」被行內 `<span>` 切開；先去掉所有 `<span …>`／`</span>`。上櫃 2009-06（只有 `irb130`）、2009-11、2012-05、2014-03。
  - **C 表頭是數字字元參照**（`&#36039; &#26009; &#24180; &#26376;`＝資 料 年 月）：報表、資料年月、資料日期在 `html.unescape` 之後找；格子本來就 unescape。上櫃 2011-10、2012-01、2012-02。
  - **D 表格屬性帶引號**：`<table border="" align="center">` 加 `<tbody>`；屬性去引號後和 `<table border align=center>` 相同就是資料表。上櫃 2017-09、2019-02（只有 `irb130`）、2026-06（只有 `irb110`）。
  - 資料表只認這三種開頭（`border align=center` 帶不帶引號、Word 的 `border=1` 那個），從開頭取到下一個 `</table>`；註腳的 `border=0` 不算；認到的不是剛好一個就整份失敗。
- **值**：回應裡的 0 照存 0，空白存 NULL。轉讓申報 2002-08～2003-04 的佔位 0 存 NULL，判準見 [DATA_SOURCES](../DATA_SOURCES.md#內部人持股設質與轉讓申報)（計入 `placeholder_rows`）。預定轉讓方式可多種並列（`一般交易 盤後定價交易`），方式與股數照原文存 `method_raw`、`method_shares_raw`。
- **身分**：月報的身分就是欄（董監合計、經理人、大股東）。轉讓申報存原文 `role_raw`，另拆 `insider_type`（`director`、`supervisor`、`manager`、`major_holder`、`specific_person`，子公司的前面加 `subsidiary_`）、`relation`（`self`、`spouse`、`minor_child`、`nominee`＝利用他人名義持有者；法人董監代表人是 `representative`、`representative_spouse`、`representative_minor_child`、`representative_nominee`）與 `via_trustee`（身分含「及由受託人持有者」是 1）；對不上這個樣式的留 NULL、不猜。變更申報（`change_note` 有「本單為變更…之申報」）是另一列，原來那列照留。
- **代號對照**：月報代號對研究 DB 該月有日線的 `stock`／`ipo` 標的，先找報表所在市場的交易所（`sii`→TWSE、`otc`→TPEx），沒有再找另一個（轉板當月列在新市場的報表，舊市場的標的當月有日線；計入 `cross_market`）；轉讓申報以申報日所在的月對。都沒有的代號只計 `unmatched`（`metadata_json.unmatched_codes`），不建標的。同一家當月已由另一市場的報表寫入時，計 `duplicate`、不覆蓋。研究 DB 上市日線從 2004-02-11、上櫃從 2007-04-23 起，所以更早的月報與轉讓申報全部是 `unmatched`。
- **名稱以數字開頭的代號**（[#1191](https://github.com/YiCheng0608/stock-lab/issues/1191)）：月報第一格是代號緊接名稱，名稱以數字開頭時讀成 6 位數（6741 接「91…」讀成 `674191`）。6 位數代號同時符合下列四點才改用前 4 位，計入 `code_split_rows`（`metadata_json.code_split_codes` 列 4 位代號）；少一點就照上一點記 `unmatched`，不猜。TDR 有 6 位代號（910322），所以不能一律截 4 位。
  - 那個 6 位數在研究 DB 不是標的（任何交易所都沒有）。
  - 前 4 位照上一點對得到該月有日線的標的。
  - 同一份月報沒有別的列已是這個 4 位代號。
  - 後 2 位數接上名稱，開頭和那個標的在研究 DB 的名稱一致：兩邊 NFKC、去空白、轉大寫後比前 4 個字（較短的名稱比到它的長度，至少 2 個字）。
- **請求規則**：同一 host 間隔至少 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，程序等到時段過了再接著送；連線錯誤、429、5xx 隔 5、10、20 秒重試（計 `retries`），其他狀態碼記失敗；同一 host 連續 5 個請求失敗就停（`aborted`）。只在有 `research-db.json` 的 DB 跑，否則 `refused`、exit 2；持有維護模式。

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1133 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不夠就停在請求之前、在 #1133 提問，不刪任何資料（#1129 決定第 7 項）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1133-insider "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli insider backfill --start 2002-01 --end <最新一期的月> --feed irb110 --feed irb130 --feed t56sb21 > /data/logs/insider.json 2> /data/logs/insider.err; echo $? > /data/logs/insider.exit'
# 有失敗時：修好 parser 先 --reapply（0 個請求），再不加 --reapply 跑一次，只重問其餘失敗的單位
```

**實測**（#1133 [回報 7273538199](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7273538199)、[7329702159](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7329702159)；#1176 [回報 7329252940](https://github.com/YiCheng0608/stock-lab/issues/1176#issuecomment-7329252940)；#1191 [回報 7378080948](https://github.com/YiCheng0608/stock-lab/issues/1191#issuecomment-7378080948)）：

- **耗時與請求**：
  - 月報：2026-11-30 15:20～16:47 台北，約 85 分鐘（含 16:00 前後的等待），1,116 個請求（`irb110`、`irb130` 各 558），全部 200、沒有 404。
  - 轉讓申報：分月 600 個單位，實際 646 個請求（#1176：第一次 132 個在 2007-07 因 `mopsov` 的 TLS 中止、試跑 2、續跑 512 個 55 分鐘、`retries` 2）；#1133 整年一次的 11 個請求不算在內。
  - 合計 1,773 個請求。
- **記憶體**：`docker stats` 每分鐘取樣，最高 91 MiB。
- **大小**：研究 DB 月報約增加 183 MB；raw `raw/siis` 399 MB、`raw/mops` 約 110 MB。
- **失敗與重讀**：第一次有 77 份月報是官方檔的壞版面（上一節的 A～D），#1176 修好後 `--reapply`（0 個請求）全部 `success`；`repaired_rows` 是 `irb110` 31 份 71 列、`irb130` 30 份 70 列。#1191 改了代號讀法（上面「名稱以數字開頭的代號」）後再 `--reapply`（2026-12-03，121 秒，0 個請求）：兩個 feed 各補 66 列（6741 的 2021-05～2026-10），`code_split_rows` 各 66、只在 6741；其餘列 `updated`／`removed` 0。
- **列數**（2026-12-03 讀回）：

  | feed | 單位 | 原文列 | 寫入 | `unmatched` | `cross_market` | `duplicate` | 其他 |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | `irb110` | 558 | 424,943 | 398,011 | 26,916 | 71 | 16 | `names_replaced` 2,597；UTF-16 12 份；`code_split_rows` 66 |
  | `irb130` | 558 | 424,943 | 398,011 | 26,916 | 71 | 16 | `names_replaced` 2,610；UTF-16 10 份；`code_split_rows` 66 |
  | `t56sb21` | 600 | 68,625 | 60,483 | 8,142 | 16 | — | `placeholder_rows` 1,946；`no_transfer` 15 |

  - 月報的列從 2004-02 起，轉讓申報的申報日 2004-02-02～2026-11-30；更早的全部是 `unmatched`（研究 DB 沒有日線）。
- **核對**：以 `html.parser` 另寫的擷取讀已存的 raw，和表逐欄比對，0 差異：
  - 月報 2008-07 上市、上櫃與 2013-07 上櫃（UTF-16）兩份報表，加上 A～D 各 1 份，以及 #1191 重讀後的上櫃 2026-10 兩份報表（各 896 列）；
  - 轉讓申報上市 5 個月。
  - 沒寫入的代號都是那個月研究 DB 沒有日線（整月沒有成交、停止買賣或已下市）。
- **覆蓋**（每年 7 月，當月有日線的 `stock`）：
  - 上市 98.7～99.7% 有月報列，缺的全部是 TDR。
  - 上櫃 2007～2026 是 100%：2021 起原本每年缺的 1 檔是 6741，#1191 重讀後補上。
  - 之後下市的公司，缺的都是當月或下月初下市。
  - `irb110`、`irb130` 同月的公司集合相同，`director_held` 不同的 0 檔（2004～2026 每年 7 月）。
  - 轉讓申報每年 1,865～4,073 筆，之後下市公司的筆數每年 19～843 筆；逐年的表見回報 7329702159。

**已知限制**：

- **TDR 不在月報裡**：研究 DB 把上市 TDR 記成 `stock`（9103、9105、910322 等），月報沒有它們的列；用月報當母體時排除 TDR。
- **下市或轉板當月沒有月報列**：月報在次月 18～30 日產生，那時已不在該市場的名單（#1129 抽樣的 7 檔都是這種）。下月初下市的也沒有列（1462、2391、5204）。
- **月報只有董監合計**：沒有逐人，也分不出配偶與法人代表人；董監持股不含法人代表人的分戶集保股數與保留運用決定權信託股數。持股增減只有董監，經理人與大股東只有持有。
- **設質只有月資料**：逐筆公告 `STAMAK03` 是倖存者名單，不用；設質比 5 日內的公告晚約 3～7 週可得。
- **可得時點**：月報只用 `data_as_of < T` 的月份，轉讓申報只用 `filed_date < T` 的列（兩者都沒有時刻）。轉讓申報是「可轉讓的股數」，實際有沒有轉讓要看事後申報，這裡沒有。
- **2003-05 以前的轉讓申報股數**：佔位 0 存 NULL（見上）。

## 董監持股不足法定成數（#1330）

研究 DB 的 `director_shortfall_monthly`：每月董事、監察人持股不足法定成數的公司與不足股數（`siis` `IRB100`），以及連續 3 個月以上不足的名單（`IRB210`），含之後下市的公司，讓「持股不足、連續 3 個月不足的公司」這類假設登記得了。來源事實（端點、欄位、法定成數規則、抽樣、限制）在 [DATA_SOURCES「董監持股不足法定成數」](../DATA_SOURCES.md#董監持股不足法定成數)，做法見 [#1326 決定](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460105996)第 1、2、4 項。正式 DB 只有 0062 建的空表，不寫入、daily 不抓。月報只有公司，沒有個人姓名。

**命令**：和[內部人持股](#內部人持股設質與轉讓申報1133)同一個 `insider backfill`，多兩個 feed（[`worker.insider_backfill`](../../backend/worker/insider_backfill.py)）；manifest、raw（`raw/siis/`）、BOM 判斷、請求規則、拒絕與維護模式、`--reapply` 都和那一節相同，`irb110`／`irb130` 的列與 `request_key` 不動。`--feed` 未指定時五個 feed 都跑。

| feed | 來源 | `source` | 起點 | 請求 |
| --- | --- | --- | --- | --- |
| `irb100` | `GET https://siis.twse.com.tw/publish/<sii\|otc>/<民國年>IRB100_<MM>.HTM` | `siis_irb100` | 2003-08 | 每市場每月 1 個 |
| `irb210` | 同上，`IRB210` | `siis_irb210` | 2003-08 起都問（實跑 2008-09 以前都是 404，見下） | 每市場每月 1 個 |

**一列是**一個市場、一個月、一份報表裡的一家公司（唯一鍵 `period_month`、`source`、`market`、`symbol`）：

| 欄位 | `irb100` | `irb210` |
| --- | --- | --- |
| `period_month`（資料年月的 1 日）、`market`（`sii`／`otc`，報表的市場）、`symbol`／`name`（原代號與名稱）、`instrument_id` | 有 | 有 |
| `shares_issued`（已發行股份總額） | 有 | NULL |
| `director_*`、`supervisor_*`：`required`（應持有）、`held`（本人實際持有）、`representative_custody`（法人代表人分戶集保）、`trust`（保留運用決定權信託）、`shortfall`（不足）；董事不含獨立董事 | 有 | NULL |
| `notified`（持股不足已通知其董監，存原值 `O.K`／`未通知`） | 有 | NULL |
| `consecutive_3m` | NULL | 真 |
| `consecutive_months`（3～12，欄「連續不足達 N 個月」）、`consecutive_over_year`（欄「連續不足逾1年以上」） | NULL | 有 |
| `source`、`data_as_of`（表頭資料日期）、`raw_payload_id`、`collected_at` | 有 | 有 |

- **值**：0 存 0，空白存 NULL（不足的那一方才有 `shortfall`，另一方空白）。應持有股數是月報依當期規則算好的，不自己套法定成數表。
- **狀態分開記**：每個 feed、市場與月一列 `ingestion_runs`（`request_key=insider_backfill:<irb100|irb210>:<sii|otc>:<YYYY-MM>`）。有列是 `success`、`records`＝寫入列數；表頭在、沒有公司是 `success`、`records` 0、`metadata_json.empty` 為真（輸出的 `empty`）；404 是 `not_published`（`metadata_json.status_code` 404，下次再問）；讀不懂是 `failed`（`metadata_json.error`，回應照樣存 raw）。
- **整份失敗、不猜**：表頭不是請求的報表（`[IRB100]`／`[IRB210]`）、資料年月不是請求的月份、沒有資料日期或資料日期不晚於該月月底、欄名不是已知版面、格數不對、代號重複、數字讀不懂、資料表找不到結尾的 `</table>`（截斷的回應，否則會讀成較少家或 0 家），都整份失敗、不寫任何列。
  - `IRB100`：資料表以表頭「應持有股數」找，剛好一個；第一列表頭「全體監察」「全體監察人」「全體監察人(不包含獨立監察人)」三種寫法都認；每列 13 格（代號名稱、11 個股數、已通知）。上櫃有 Word 轉出的版面（`MsoNormalTable`、行內 `<span>`），和 IRB110 的 B 一樣先去掉 `<span>`；名稱截斷的 A 照 IRB110 修。
  - **官方檔的三種壞版面**（[#1364](https://github.com/YiCheng0608/stock-lab/issues/1364)，只對 `irb100`／`irb210`，`irb110`／`irb130` 的讀法不變）：先修，再照上面的規則核表頭、格數、數字，核不過仍整份失敗；修過的記在 `metadata_json` 與輸出的計數。
    - **少 `</TR>` 的列**（`IRB100`）：一列沒有 `</TR>`、下一個 `<tr>` 直接開始時，那一列在下一個 `<tr>` 前結束（否則兩家讀成一列 26 格）；沒有 `</TR>`、到下一個 `<tr>` 之前什麼都沒有的 `<tr>` 不算一列（上市 2013-05 在 8105 那列前多一個空的 `<tr>`）。計 `unclosed_rows`（列數）。有 `</TR>` 的空列、同一個 `<tr>` 裡有兩家的格，照舊整份失敗。
    - **表尾的註被讀進資料表**（`IRB100`）：資料表少了 `</TABLE>`，註腳表（`<TABLE BORDER=0><TR><TH>註：…`）的列落進資料表。只有最後一家之後、只有 `<TH>` 的連續列、而且第一列以「註」開頭，才當成註跳過，計 `note_rows`（列數）；資料區中間的同樣列、不以「註」開頭的、註之後還有公司的，照舊整份失敗。
    - **資料日期在 Word 的智慧標籤裡**（`IRB100`、`IRB210`）：Word 版把日期包成 `<st1:chsdate …>102/07/19</st1:chsdate>`；找不到資料日期時去掉 `<st1:…>` 標籤再找一次，找到的計 `tagged_data_day`（份數）。讀到的日期照舊要晚於該月月底。
  - `IRB210`：資料表以「連續持股」找，剛好 2 列、各 12 格：第一列是「連續不足達 3～12 個月」與「逾1年以上」，每欄的期間（`105/04-06`、`104/12-105/06`）要結束在請求的月份；第二列每格是 `<br>`（Word 版也可能是段落 `<p>`）分開的「代號 名稱」，`無` 或空白是沒有公司；名稱裡又出現一組「代號 名稱」（少了分隔，兩家黏成一行）就整份失敗。表下的註（例如某公司何時補足）不讀，留在 raw。
- **代號對照**：同內部人持股（該月有日線的 `stock`／`ipo`，先報表的市場再另一個，計 `cross_market`；名稱以數字開頭的 6 位數照 #1191 的四點改用前 4 位，計 `code_split_rows`）。不同的是**對不到的代號照樣存一列**，`instrument_id` 留空、原代號與名稱照存（`metadata_json.unmatched_codes` 列前 200 個），不建標的；同一家同月出現在兩個市場的報表時兩列都留（`market` 不同）。研究 DB 上市日線從 2004-02-11、上櫃從 2007-04-23 起，所以更早的列 `instrument_id` 全部留空。

**可得時點**：月份 m 的名單在表頭的**資料日期**（`data_as_of`，次月 18～31 日；不晚於月份 m 月底的整份失敗）才產生，訊號日 T 只用 `data_as_of < T` 的列。`IRB210` 的「連續 N 個月」是到月份 m 為止，同樣用 `data_as_of < T`。

**輸出**：同內部人持股（`feeds` 下各 feed 的計數），多一個 `empty`（0 家的月數），以及上面三種壞版面的 `unclosed_rows`、`note_rows`、`tagged_data_day`。回報各年列數與對不到的代號以表的 SQL 為準，例如：

```sql
-- 各年、各報表、各市場的列數與對不到 instruments 的列數
select strftime('%Y', period_month), source, market, count(*), sum(instrument_id is null)
from director_shortfall_monthly group by 1, 2, 3;
-- 對不到 instruments 的代號
select symbol, name, source, market, count(*), min(period_month), max(period_month)
from director_shortfall_monthly where instrument_id is null group by 1, 3, 4 order by 1;
-- 每個市場、月、報表的狀態（success 再分有列與 0 家）
select source, json_extract(sl_json(metadata_json), '$.market'), status,
       sum(coalesce(json_extract(sl_json(metadata_json), '$.empty'), 0)), count(*)
from ingestion_runs where run_type = 'insider_backfill_period' and source in ('irb100', 'irb210')
group by 1, 2, 3;
```

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1330 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用（raw 約 35 MB、DB 不到 10 MB）；不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1330-shortfall "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli insider backfill --start 2003-08 --end <最新一期的月> --feed irb100 --feed irb210 > /data/logs/director-shortfall.json 2> /data/logs/director-shortfall.err; echo $? > /data/logs/director-shortfall.exit'
# 有失敗時：修好 parser 先 --reapply（0 個請求），再不加 --reapply 跑一次，只重問其餘失敗與 404 的單位
```

全歷史約 2 × 2 × 280 ≈ 1,120 個請求，間隔 3.5 秒加上等待約 70～80 分鐘。

**實跑**（2026-12-08，`v1.2.107`，[回報 7493421005](https://github.com/YiCheng0608/stock-lab/issues/1330#issuecomment-7493421005)）：

- **耗時**：`insider backfill --start 2003-08 --end 2026-10 --feed irb100 --feed irb210`，01:40 起跑、03:05 結束，5,113.6 秒；1,116 個請求（558 × 2），`retries` 0。`status: partial`、exit 2，因為有 7 份讀不懂（見下）。
- **結果**：`IRB100` 14,459 列（上市 5,937、上櫃 8,522），`IRB210` 10,136 列（上市 4,073、上櫃 6,063）。0 家的月 0 個。

| feed | 市場 | 月份 | success | 404（`not_published`） | 讀不懂（`failed`） | 列數 | 對不到 `instruments` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `irb100` | 上市 `sii` | 279（2003-08～2026-10） | 276 | 0 | 3 | 5,937 | 185 |
| `irb100` | 上櫃 `otc` | 279 | 276 | 0 | 3 | 8,522 | 765 |
| `irb210` | 上市 | 279 | 217 | 62 | 0 | 4,073 | 39 |
| `irb210` | 上櫃 | 279 | 216 | 62 | 1 | 6,063 | 147 |

- **404**：只有 `IRB210` 的 2003-08～2008-09，兩個市場各 62 個月；2008-10 以後 0 個。
- **對不到 `instruments`**：1,136 列（`IRB100` 950、`IRB210` 186），264 組代號 × 報表 × 市場。2003～2007 有 718 列，多半是研究 DB 還沒有日線的時候；2008 年以後 418 列、每年 1～64 列。`cross_market` 3 列（`IRB100`）。
- **讀不懂的 7 份**（回應都已存 raw）：[#1364](https://github.com/YiCheng0608/stock-lab/issues/1364) 逐份打開 raw 確認原因，修好讀檔（上面「官方檔的三種壞版面」）；研究 DB 已以 `--reapply`（0 個請求）補上，見下面兩點。

| feed | 市場 | 月份 | 錯誤 | 原因（看 raw） | 修好後 |
| --- | --- | --- | --- | --- | --- |
| `irb100` | 上市 | 2007-04 | `a row of 26 cells: ['2314台揚科技']` | 2314 那一列少了 `</TR>`，下一列 `<tr>` 直接開始，兩家讀成一列 26 格（13 × 2） | 14 家，`unclosed_rows` 1 |
| `irb100` | 上市 | 2008-04 | `a row of 26 cells: ['2820中華票券']` | 同上（2820） | 15 家，`unclosed_rows` 1 |
| `irb100` | 上市 | 2018-05 | `a row of 26 cells: ['2365昆盈企業']` | 同上（2365，另有一列也少 `</TR>`） | 36 家，`unclosed_rows` 2 |
| `irb100` | 上櫃 | 2025-04 | `a row of 26 cells: ['3580友威科          ']` | 同上（3580） | 12 家，`unclosed_rows` 1 |
| `irb100` | 上櫃 | 2007-06 | `a row of 0 cells: []` | 一般版面（開頭的「saved from url」是存檔註記，不是 Word 版）；資料表少了 `</TABLE>`，註腳表的 3 列 `<TR><TH>註：…` 落進資料表 | 30 家，`note_rows` 3 |
| `irb100` | 上櫃 | 2013-06 | `no 資料日期` | Word 版，日期包在智慧標籤 `<st1:chsdate>` 裡（不是另一個儲存格） | 46 家，`tagged_data_day` |
| `irb210` | 上櫃 | 2013-06 | `no 資料日期` | 同上 | 32 家，`tagged_data_day` |

- **`--reapply` 的預期**（#1364 [回報 7503252836](https://github.com/YiCheng0608/stock-lab/issues/1364#issuecomment-7503252836) 的離線比對：研究 volume 已存的 992 份回應、抓取時間 2026-12-08 01:40～03:05 台北，master 與 #1364 的讀法各讀一次，0 個請求）：master 讀不懂、#1364 讀得懂的正好上表 7 份，其餘 985 份輸出逐列相同。研究 DB 跑 `insider backfill --start 2003-08 --end 2026-10 --feed irb100 --feed irb210 --reapply` 時，7 個單位 `success`、新增 185 列（`IRB100` 上市 65、上櫃 88，`IRB210` 上櫃 32），其餘單位 `changed 0`；`IRB210` 的 124 個 404 月沒有 raw，記 `not_answered`。計數：`irb100` `unclosed_rows` 6（上表 5 列，加上市 2013-05 空的 `<tr>` 1 列，該月輸出不變）、`note_rows` 3、`tagged_data_day` 1；`irb210` `tagged_data_day` 1。之後的列數：`IRB100` 14,612（上市 6,002、上櫃 8,610）、`IRB210` 10,168（上市 4,073、上櫃 6,095）。
- **`--reapply` 實跑**（2026-12-08，[#1364 回報 7504510080](https://github.com/YiCheng0608/stock-lab/issues/1364#issuecomment-7504510080)）：和上一點的預期相同。0 個請求、`retries` 0、56.5 秒，exit 0、`status: success`，新增 185 列。
  - `irb100`：`success` 558、`failed` 0；`inserted` 153、`unchanged` 14,459；`unclosed_rows` 6、`note_rows` 3、`tagged_data_day` 1。
  - `irb210`：`success` 434、`failed` 0、`not_answered` 124（沒有 raw 的 404 月）；`inserted` 32、`unchanged` 10,136；`tagged_data_day` 1。
  - 兩個 feed 的 `updated`／`removed` 都是 0。表的總列數：`IRB100` 上市 6,002、上櫃 8,610，`IRB210` 上市 4,073、上櫃 6,095。7 份都已補，沒有讀不懂的月份。

**限制**：

- **樣本小**：`IRB100` 每月每市場約 10～50 家。
- **`IRB210` 的最早月份**：上市、上櫃都是 2008-10，實跑確認 2003-08～2008-09 兩市都 404（上面的實跑）。2008-10 以前的連續不足要自己從 `IRB100` 逐月串，`IRB100` 本身也用紅字標連續 3 個月不足的公司（不讀，留在 raw）。
- **只有不足的公司**：沒有列的月不代表那家持股足夠以外的事（例如當月下市、不在報表）。金控子公司不在報表裡（表頭「不含金控子公司」）。
- **研究工具還沒讀這張表**，等登記用到它的假設時再定。

## 股利與減資的董事會決議（#1273）

研究 DB 的股利與減資董事會決議公告（`corporate_decisions`，一則公告一列），讓「股利宣告」這類假設登記得了。來源、分類規則（`rule_version`）、可得時點與覆蓋見 [DATA_SOURCES](../DATA_SOURCES.md#股利與減資的董事會決議)，做法見 [#1270 決定](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430745258)。正式 DB 只有 0057 建的空表，不寫入。`events`、`corporate_actions` 都不動。

**命令**：[`worker.board_decisions`](../../backend/worker/board_decisions.py)，`decisions backfill --start <查詢日> --end <查詢日> [--reapply] [--fallback-raw-dir /prod/raw]`，**0 個請求**。

- **讀哪些 raw**：`raw_payloads` 裡 `source=mops`、endpoint 是 `t05st02`、`data_as_of`（查詢日）在範圍內的每一份。同一個查詢日有幾份（daily 與回補各抓一次）就全部讀，合成一份清單。回 406「查無相符資料」是空清單，不算失敗。本 volume 沒有的檔（種子列，2026-08-03～11-13）從 `--fallback-raw-dir` 照同一個相對路徑讀，和[官方成交筆數的重讀](#官方成交筆數的重讀1094)相同。
- **一則公告一列**：鍵是代號、發言日期、發言時間與序號（`serialNumber`）。晚上的公告同時在當天與隔天的清單裡，歸較早的查詢日（`query_date`，`raw_payload_id` 是那天第一份有它的 raw）。所有市場別都讀：`marketKind` 只存進 `market_kind_at_query`，下市股的 `pub` 列照收。主旨不屬於任何一類的不存。
- **對標的**：代號相同、`stock`／`ipo`、發言日期落在標的第一根到最後一根日線之間，不分交易所，所以轉板前的公告對到舊交易所的標的。都不在範圍內時，取前後 7 天內最近的一個（`SLACK_DAYS`，例如上市前幾天的決議）。結果有下列幾種，前三種的列照存、`instrument_id` 留空：
  - `unmatched`：沒有標的，例如興櫃、公開發行，或研究 DB 沒有日線的年份（上櫃 2007-04-23 以前）；
  - `ambiguous`：兩個標的都在範圍內；
  - `code_reuse`：落在[日線排除清單](#研究工具的日線排除清單)的 `code_reuse` 範圍，而且 DB 有舊公司（同研究工具的判斷：`first` 是 `null` 時從最早算起，第一根日線前放寬的那幾天也算在內）；
  - `matched`：對到。
- **manifest**：每個查詢日一列 `ingestion_runs`（`run_type=board_decisions_day`、`request_key=board_decisions:<YYYY-MM-DD>`，`metadata_json` 記 raw id、`rule_version` 與計數），一天一個 commit，中斷後重跑就是續跑。已 `success` 的查詢日不再讀，之後那天才多了一份 raw 也一樣，要加 `--reapply` 才會讀到；`--reapply` 全部重讀重寫，用在分類規則改版、標的變動或補了已成功日子的 raw 之後，沒有差異時 `changed 0`。
- **整天失敗、不猜**：某天任一份 raw 的 SHA-256 不符、`code` 不是 200 或 406、欄名不是 `發言日期`～`主旨`、某列沒有 `marketKind`、序號不是整數、發言日期不是查詢日或前一天、發言時間讀不懂，那天記 `failed`、不寫任何列；整體是 `partial`、exit 2，`failed_days` 列前 20 天與原因。檔案在兩個 volume 都找不到的那一份略過、計入 `missing_captures`（`missing_capture_days` 列出查詢日與 raw id，manifest 記 `missing_raw_payload_ids`），條件是同一天還有別份讀得到：舊日期的清單是事後查的，晚抓的那份包含早抓的內容。研究 DB 只有 2023-11-22 是這樣：3 份裡 raw 14500 的檔不在，另兩份內容相同（173 列，[#1280](https://github.com/YiCheng0608/stock-lab/pull/1280)）。同一天沒有任何一份讀得到時，那天失敗。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。

**輸出**：一個 JSON。`requests`（永遠 0）、`days`／`success`／`failed`／`done_before`／`empty_days`、`days_without_capture` 與 `longest_gaps`（沒有 raw 的連續日，最長 5 段）、`list_rows`（清單列數）、`classified`（清單裡屬於某一類的列，含已歸較早查詢日的）、`kept`（這次跑的查詢日實際持有的列；`kinds`、`matched` 等計數都只算這些，同一則公告不算兩次）、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`earlier_query`（已歸較早查詢日的列）、`kinds` 與 `kinds_by_query_year`、`matched`／`unmatched`／`ambiguous`／`code_reuse`、`captures_read`（從研究 volume、從 `/prod` 讀的份數）、`missing_captures`、`duration_seconds`。進度每月一行 JSON 寫在 stderr。輸出是這一次跑到的查詢日的數字，沒跑的日子（`done_before`）不算在內；回報各年、各 `kind` 的列數與對不到標的的列數以表的 SQL 為準（例如 `select strftime('%Y', announced_date), kind, count(*) from corporate_decisions group by 1, 2`），命令輸出只當進度。

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1273 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1273-decisions --network none \
  "${R[@]}" -v stock-lab_stock-data:/prod:ro "$IMG" \
  sh -c 'python -B -m worker.cli decisions backfill --start 2004-02-01 --end 2026-11-13 --fallback-raw-dir /prod/raw > /data/logs/decisions.json 2> /data/logs/decisions.err; echo $? > /data/logs/decisions.exit'
```

**實跑**（2026-12-05，`v1.2.101`，[回報 7435638507](https://github.com/YiCheng0608/stock-lab/issues/1273#issuecomment-7435638507)）：

- **耗時**：`init-db` 0056→0057 花了 1 小時 45 分；回補 2004-02-01～2026-11-13 花了 122 秒。
- **結果**：0 個請求；7,037 個查詢日都是 `success`，0 天失敗；共 46,806 列。
  - 各類列數：`dividend` 32,552、`no_dividend` 8,154、`rsa_cancel` 1,736、`amendment` 1,693、`treasury_cancel` 1,003、`capital_reduction_loss` 704、`capital_reduction_other` 524、`capital_reduction_cash` 440。
- **對標的**：
  - 下市股 2,378 列，其中 2,300 列標 `pub`；轉板股 452 列。
  - 對不到標的 8,708 列（含 `code_reuse` 26），分兩種：
    - 4,383 列是研究 DB 沒有這個代號，例如興櫃、從未上市櫃。
    - 4,325 列是有這個代號，但發言日期不在任何標的的日線範圍內，例如上市前在興櫃時的公告。
- **讀檔**：研究 volume 9,095 份、正式 volume 104 份。2023-11-22 的 raw 14500 在兩個 volume 都沒有檔，略過。
- **2024-09-28～2026-08-02**：用 [#1276](https://github.com/YiCheng0608/stock-lab/issues/1276) 補的 raw（run 61963～61968），674 個查詢日，5,433 列。

**已知缺口**：

- **2026-11-14 以後沒有 `raw_payloads` 列**：研究 DB 的 raw 索引只到 2026-11-13，正式 volume 之後的檔讀不到（`--fallback-raw-dir` 只補「有列、缺檔」）。研究 DB 有了那段的列之後，以同一個命令補跑那段（`--start 2026-11-14 --end <最後一天>`；新的查詢日沒有 manifest，不必加 `--reapply`），晚上的公告由較早的查詢日接手，不會重複（[#1273 決定](https://github.com/YiCheng0608/stock-lab/issues/1273#issuecomment-7431132150)）。
- **週末的公告**：2012 年 5 月起只在交易日查，週六與週日白天的公告原本不在 raw 裡（2013 年以後每年約 1～16 則；週日 17:30 以後的在週一的清單）。由 #1365 補 raw 與 `events` 後，以上面的命令補跑（新的查詢日沒有 manifest，不必加 `--reapply`），見[週末與 2026-11-14 以後的重大訊息](#週末與-2026-11-14-以後的重大訊息1365)。
- **一年多次配息的配對**：表只有公告，沒有股利所屬期間與每股金額。季配息的決議和除權息列要一對一配對時，「上一次除權息之後最近一次決議」會錯開一期，見 [DATA_SOURCES](../DATA_SOURCES.md#股利與減資的董事會決議) 的限制。
- **公司名稱與市場別是查詢當下的**：表不存名稱；`market_kind_at_query` 不能當作公告當時的市場。

## 減資條件（#1322）

研究 DB 每一次減資停止買賣（`trading_halts`）的每仟股換發新股數、每股退還現金、（上市）原股每股現金股利與現增欄，寫進 `capital_reduction_terms`（一個停止買賣一列，以 `trading_halt_id` 一對一），讓減資的大小分得出來、股數類特徵能調整減資。來源、欄位、核對與限制見 [DATA_SOURCES](../DATA_SOURCES.md#減資條件)，做法見 [#1319 決定](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7453054574)。正式 DB 只有 0059 建的空表，不寫入；`trading_halts` 本身不動（不加欄、不改既有列）。

**命令**：[`worker.capital_reduction_terms`](../../backend/worker/capital_reduction_terms.py)，`reduction-terms backfill [--start <恢復買賣日>] [--end <恢復買賣日>] [--reapply] [--max-requests N]`，範圍未指定就是 `trading_halts` 的全部列（TWSE 2011-01 起、TPEx 2013-01 起）。

- **上市**：每列 1 個 `TWTAVUDetail` 請求，參數取該列 `details_json` 的「詳細資料」（`<代號>  ,<YYYYMMDD>`）。`TWTAUU` 把同一次停止買賣列成好幾列時，`trading_halts` 只有一列，所以只問一次；兩列指到同一個詳細資料時也只問一次。每個回應存 raw（`source=twse`），`data_as_of` 是詳細資料的日期。回應沒有列（`沒有符合條件`，或 `data` 是空陣列）的照樣寫一列，`listed=false`、值全留空。回應的「停止買賣日期」要落在這一列的停止買賣裡（`halt_start` 前 14 天起、恢復買賣日前一天止；`trading-halts` 會依日 K 移動或推得 `halt_start`，例如 `halt_start` 是週六、官方寫下週一），所以同一檔另一次減資的條件不會寫進來。研究 DB 402 列、402 個不同的詳細資料（2026-12-06），約 402 個請求。
- **上櫃**：讀該列已存的 `revivt`「詳細資料」HTML（每壹仟股換發新股票、每股退還股款、現金增資總股數、現金增資認購價），**0 個請求**；`raw_payload_id` 是該停止買賣自己的 raw。上櫃沒有現金股利欄，`cash_dividend_per_share` 一律留空；研究 DB 300 列的現金增資三欄都是 `NA`（2026-12-06）。
- **缺值**：`NA`、`-`、`--`、空白或來源沒有的欄位留空，不補零；來源寫 `0` 的照存 0。
- **冪等**：已用同一個詳細資料問過的上市列不再問；上櫃每次都重讀 `details_json`（0 個請求）。重跑寫入 0 列、全部 `unchanged`、0 個請求。`--reapply` 讓上市列改讀已存的回應重寫（0 個請求），用在解析改版之後；沒有列的上市停止買賣（例如 0059 降級再升回、表被清空）改讀同一個 endpoint 最新一份已存的 raw（`source=twse`），找不到才送請求。`trading-halts` 改寫了某列的詳細資料時，那一列下次會再問一次。
- **失敗不猜**：請求失敗、回應不是這個版面（`stat` 不是 OK 也不是查無資料、OK 卻沒有 `data` 鍵、缺必要欄、多於一列、代號不同、停止買賣日期不在這次停止買賣裡；上櫃詳細資料一組 `<th>`／`<td>` 都沒有）或值不是數字的列，不寫、計入 `failed`，下次跑再問；回應的 raw 照樣留著。連續 5 個請求失敗就停（`stopped`）。
- **請求間隔**：同 host 至少 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，命令自己等。一列一個 commit，中斷後重跑就是續跑。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不送請求、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。

**可得時點**：`TWTAUU`／`revivt` 在停止買賣開始前就列出，比例在董事會決議時就定了，但研究 DB 沒有決議全文。研究用保守的規則：**訊號日 T 只用 `halt_start` ≤ T 的減資條件**（停止買賣第一天起才算知道）。

**輸出**：一個 JSON。`halts`（範圍內的停止買賣列數）、`requests`、`stopped`、`remaining`（這次沒寫成的列）、`changed`；`exchanges` 下各交易所的 `halts`／`inserted`／`updated`／`unchanged`／`failed`／`not_listed` 與 `nulls`（各欄留空的列數）；`failed_halts`、`not_listed` 逐列列出（各前 200 列：`trading_halt_id`、代號、恢復日）；`duration_seconds`。每送 25 個請求在 stderr 印一行進度。一次跑一筆 `ingestion_runs`（`run_type=capital_reduction_terms`，`metadata_json` 記上面的計數）。回報各年、各市場、各減資原因的列數以表的 SQL 為準，例如：

```sql
select strftime('%Y', h.resume_date), h.exchange, h.reason_detail, count(*), sum(i.status = 'delisted')
from capital_reduction_terms t
join trading_halts h on h.id = t.trading_halt_id
join instruments i on i.id = h.instrument_id
group by 1, 2, 3;
```

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1322 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑（命令也會在那段與偶數整點前後等）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1322-terms "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli reduction-terms backfill > /data/logs/reduction-terms.json 2> /data/logs/reduction-terms.err; echo $? > /data/logs/reduction-terms.exit'
# 有失敗（exit 2）時：同一個命令再跑一次，只重問失敗與沒跑到的上市列
```

**實跑**（2026-12-07，`v1.2.104`，[回報 7470632525](https://github.com/YiCheng0608/stock-lab/issues/1322#issuecomment-7470632525)）：

- **耗時**：10:48:26 起跑、11:12:14 結束，1,424.2 秒，exit 0；402 個請求。
- **結果**：`status=success`（run 76043），`halts` 702、`remaining` 0、`changed` 702。上市 402 列、上櫃 300 列都是 `inserted`，`failed` 0、`not_listed` 0；`trading_halts` 的 702 列在表裡都有一列。下市股 42 列。
- **各原因**：上市彌補虧損 185、退還股款 217；上櫃彌補虧損 211、現金減資 89。
- **留空的欄**：`new_shares_per_thousand`、`refund_per_share` 兩市場都沒有留空；上櫃 300 列的 `cash_dividend_per_share`、`capital_increase_shares`、`subscription_price` 全部留空。
- **參考價核對**（公式見 [DATA_SOURCES](../DATA_SOURCES.md#減資條件)）：0.01 以內的是上市 399 列、上櫃 300 列全部；不能算 1 列（6108 競國，恢復日 2026-12-18，`TWTAUU` 的收盤與參考價還是 `-`）；超過 0.01 的 2 列見下面的限制。
- **照面額退還**（每股退還＝10 ×（1 − 換發股數／1000），容差 0.0005 元）：上市退還股款 217 列中 216 列、上櫃現金減資 89 列中 87 列。不是的 3 列每股差不到 0.01 元（2419 仲琦、3141 晶宏、1584 精剛），原因沒有查證。

**限制**：

- **1513 中興電（恢復日 2014-12-10）的明細漏了息值**：看起來是除息併辦，`TWTAVUDetail` 的「原股每股配發現金股利」寫 0，`corporate_actions` 在 2014 年也沒有 1513 的除息列。照公式算出 20.9714，官方參考價 20.05，反推的息值約 0.80 元。用這一列算減資後價格時，要另外扣約 0.80 元的息。
- **5906 台南-KY（恢復日 2016-07-14）差 0.0113**：官方值比照公式算出、捨去到分的 5.69 少 1 分，原因沒有查證。

## 面額變更停止買賣（#1349）

研究 DB 的 `trading_halts` 回補面額變更的停止買賣（`reason=par_value_change`，`source=twse_twtb8u`／`tpex_pvchgrslt`），讓第三十七輪起的工具以同一個參數 `capital_reduction` 還原它們（[策略證據「減資停止買賣的還原」](../spec/evidence.md#第-2-步的工具)）。來源、欄位、收法與限制見 [DATA_SOURCES](../DATA_SOURCES.md#面額變更停止買賣)，做法見 [#1346 決定](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477646656)。**不寫 `corporate_actions`**：`research_report.load_actions` 讀全部 `corporate_actions`，寫進去會改到凍結工具的 panel。

**命令**：`trading-halts --start 2019-01-01 --end 2026-12-07 --reason par_value_change`（[CLI](CLI.md#現有-worker-cli)）。

- **請求**：2 個（上市、上櫃各 1 個，不同 host），一個請求回整段；上櫃的起日夾到 2019-09-09，輸出 `not_published_before` 的 `tpex_pvchgrslt`。`--reason par_value_change` 只問面額變更的表，減資的列（`twse_twtauu`／`tpex_revivt`）不重建、不動，`capital_reduction_terms` 也不動（它只讀減資的 `source`）。
- **應有的列**：24 列（上市 10、上櫃 14），和 #1346 AC-2 [7477472555](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477472555) 的表逐列相同：`halt_start`＝官方停止買賣日、`resume_date`＝官方恢復日；上市 10 列的 `last_trade_date` 是 `halt_start` 前最後一根日線（`last_trade_from_bars` 10），上櫃留空。`--end` 寫 2026-12-07：之後才列出的停止買賣（例如 2026-12-28 恢復的 6870）不在這次回補裡。
- **重跑**：同一段再跑寫入 0 列、全部 `unchanged`。
- **之後讀到它的工具**：
  - `round37_research` 第 3 版：panel 的還原、`--coverage-only` 的 `reductions` 與「持有中碰上 `trading_halts`」的另列。
  - `forward_watch` 的「前瞻另列」（`listed/reductions.md`）：持有中碰上面額變更的部位也列出，只列出、不進判定與金樣。
  - `round33_research`（AR2，`round37_research` 的 AR2 重疊也經它）讀全部 `trading_halts` 的 `halt_start`、`resume_date`：持有期間碰到停止買賣的另列（`held_parts` 的 `halted`、`delayed`，只列出、不進判定）會把面額變更也算進去。定義雜湊與判定不變，但回補之後在研究 DB 重跑的這一項另列可能和回補之前不同。
- **跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1349 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps，有 research-* 在跑時不起跑
# 不在台北 21:30～23:30 與偶數整點前後 10 分鐘起跑；送證交所之前確認沒有 research-* 正在打 www.twse.com.tw
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run --rm --name research-1349-halts "${R[@]}" "$IMG" \
  python -B -m worker.cli trading-halts --start 2019-01-01 --end 2026-12-07 --reason par_value_change
# 讀回：24 列，逐列對 #1346 AC-2 的表
docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \
  python -B tools/research/read_db.py --sql - <<'SQL'
select h.exchange, i.symbol, h.halt_start, h.resume_date, h.last_trade_date, h.reason_detail, h.source
from trading_halts h join instruments i on i.id = h.instrument_id
where h.reason = 'par_value_change' order by h.resume_date, h.exchange;
SQL
```

回補之後跑一次 `round37_research` 第 3 版的 `--coverage-only`（[策略證據](../spec/evidence.md#第-2-步的工具) round37 段的跑法）。

**實跑**（2026-12-08）：

- **研究 DB 回補**（`v1.2.108`，[回報 7493696201](https://github.com/YiCheng0608/stock-lab/issues/1349#issuecomment-7493696201)）：03:19 跑完、exit 0，2 個請求。`twse_twtb8u` inserted 10（`last_trade_from_bars` 10）、`tpex_pvchgrslt` inserted 14，`warnings` 空，`not_published_before` 上櫃 2019-09-09。讀回 24 列和 #1346 AC-2 的表逐列相同。研究 DB 已在 head（`0064_large_trader_positions`），沒跑 `init-db`。
- **round37 第 3 版 `--coverage-only`**（`v1.2.108`，[回報 7493829548](https://github.com/YiCheng0608/stock-lab/issues/1349#issuecomment-7493829548)）：03:21 起跑、03:30 結束，exit 0，578 秒（載入 556 秒），峰值 1.44 GB。`definitions_sha256` `c9a76aa0268158bb8aa27a1efcb995976893e74927b8c5ec601ff6dbd3a2c1d2`。`reductions` read 416、applied 416、skipped 0（第 2 版是 415／415，多的 1 列是探索段唯一的面額變更 6548，恢復日 2019-09-09）。持有中碰上停止買賣的 AX1 172 檔次、基準 1,771 檔次，還原後殘留不是 0 的 0 列。
- **減資與面額變更不重疊**（同一則回報）：同一檔、`[halt_start, resume_date]` 重疊的減資列與面額變更列 0 組，恢復日相同的 0 組，所以研究 DB 沒有同一次停止買賣被乘兩次因子的情況。
- **正式 DB**（[回報 7490788497](https://github.com/YiCheng0608/stock-lab/issues/1349#issuecomment-7490788497)）：在 `stock-lab-scheduler-1` 跑 `trading-halts --start 2024-09-30 --end 2026-12-08 --reason par_value_change`，01:41:59～01:42:06，exit 0，2 個請求。run 5502 `success`、`records` 14：`twse_twtb8u` inserted 7（`last_trade_from_bars` 7）、`tpex_pvchgrslt` inserted 7，`rejected`、`conflicts`、`outside_universe` 都是 0。14 列和 #1346 AC-2 第 11～24 列逐列相同。

## 經理人異動（#1324）

研究 DB 的經理人異動：把已存的重大訊息主旨（`events`）依規則分類，一則公告一個職稱寫一列 `management_changes`，讓經理人到任、離職的事件研究登記得了。來源、現行規則 `management_change_v2`（[#1355](https://github.com/YiCheng0608/stock-lab/issues/1355)；v1 是 #1324）與試算見 [DATA_SOURCES](../DATA_SOURCES.md#經理人異動)，做法見 [#1319 決定](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7453054574)第 1、2 項。正式 DB 只有 0060 建的空表，不寫入；`events` 本身不動。

**命令**：[`worker.management_changes`](../../backend/worker/management_changes.py)，`management-changes backfill [--start <發言日期>] [--end <發言日期>] [--reapply]`，**0 個請求**。`--start` 未指定是 2004-02-01（不可更早），`--end` 未指定是 `events` 重大訊息的最後一天。

- **讀哪些列**：`events` 的 `source=mops_material_information`、`event_type=material_information`、發言日期（`event_date`）在範圍內的每一列，含 #1277 補的下市與轉板股。只讀 `id`、`instrument_id`、`event_date`、`title` 與 `details_json` 的發言時間。
- **一則公告一個職稱一列**：鍵是 `(event_id, role)`。存 `instrument_id`（照 `events`）、`announced_date`（發言日期）、`announced_time`（發言時間 HH:MM:SS，`events` 沒有或讀不懂的留空）、`role`、`change_hint`、`amendment`、`title`（主旨，不含同日後綴）與 `rule_version`。每列以 `event_id` 追得回原本的 `events` 列；`events` 的列被刪時，它的列跟著刪（`ON DELETE CASCADE`）。
- **冪等**：每次都重算範圍內的全部公告，和表裡的列比對：相同的不動（`unchanged`），不同的改寫（`updated`），規則不再給的刪掉（`removed`）。重跑寫入 0 列、全部 `unchanged`。一個日曆年一個 commit，中斷後重跑就補完。
- **換規則版本**：表裡同時只有一個版本。表裡任何地方有別的 `rule_version` 的列時，在寫入前檢查：範圍外有舊版的列就一律失敗（`failed`、exit 1，不寫任何列；加 `--reapply` 也一樣，改用涵蓋它們的範圍再跑，不加 `--start`／`--end` 就是整張表），所以只補最近幾天不會讓兩個版本並存；範圍內有舊版的列時，不加 `--reapply` 就失敗，加了就照現行版本改寫，舊版的列不保留（舊規則在程式的 Git 歷史裡），輸出的 `replaced_rule_versions` 記被改寫的版本與列數。中途中斷時，還沒跑到的年份仍是舊版，以同一個 `--reapply` 命令再跑一次。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。

**可得時點**：照[股利與減資的董事會決議](#股利與減資的董事會決議1273)：**訊號日 T 只用發言日期 < T 的公告**（`announced_date < T`）。發言時間多半在收盤後（`management_change_v2` 寫進表的公告，含補充更正：2023 年 2,069 則裡 2,041 則在 13:30 以後；#1355 以研究 DB `events` 唯讀匯出離線重算，資料到 2026-11-13；研究 DB 的 `--reapply` 實跑寫的表各年公告數與它相同，見下面的實跑），當天的公告不算當天知道。

**輸出**：一個 JSON。`requests`（永遠 0）、`rule_version`、`replaced_rule_versions`、`events_read`（範圍內讀到的重大訊息列數）、`announcements`（寫進表的公告：有職稱與異動字詞，不是別家公司、不是股務資本事項）、`own_announcements`（其中不是補充／更正／簡歷的）、`amendments`、`subsidiary_not_written`（別家公司的經理人：主旨有子公司、孫公司、子行、母公司或是代公告，只計數）、`subsidiary_with_own`（其中主旨也有「本公司」的）、`subsidiary_by_word`（依字詞分開：`子公司`、`孫公司`、`子行`、`母公司`、`代公告` 各自的 `announcements` 與 `with_own`；一則有兩個字詞的兩邊都算，所以加總可能大於 `subsidiary_not_written`）、`capital_matter_not_written`（股務、資本事項，只計數）、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`roles`（各職稱的列數）、`change_hints_own`（不含補充更正的公告的 `change_hint` 分布，`none` 是留空）、`by_year`（各年的 `announcements`、`own_announcements`、`own_companies`（不同的 `instrument_id` 數）、`amendments`、`subsidiary`、`subsidiary_with_own`、`rows`）、`duration_seconds`。進度每年一行 JSON 寫在 stderr。回報各年的公告數、公司數與之後下市的公司數以表的 SQL 為準，例如：

```sql
select strftime('%Y', m.announced_date), count(distinct m.event_id), count(distinct i.symbol),
       count(distinct case when i.status = 'delisted' then i.symbol end)
from management_changes m join instruments i on i.id = m.instrument_id
where not m.amendment
group by 1;
```

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1324 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1324-management --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli management-changes backfill > /data/logs/management-changes.json 2> /data/logs/management-changes.err; echo $? > /data/logs/management-changes.exit'
```

**換成 v2**：表裡原本是 v1 的列，所以加 `--reapply`、不加 `--start`／`--end`（[#1355](https://github.com/YiCheng0608/stock-lab/issues/1355) 範圍第 4 點）。2026-12-08 已在研究 DB 跑過，結果見下面的實跑：

```bash
# IMG＝含 #1355 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
docker run -d --name research-1355-management --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli management-changes backfill --reapply > /data/logs/management-changes-v2.json 2> /data/logs/management-changes-v2.err; echo $? > /data/logs/management-changes-v2.exit'
```

**實跑**：

- **v1**（2026-12-07，`v1.2.104`，[回報 7471082256](https://github.com/YiCheng0608/stock-lab/issues/1324#issuecomment-7471082256)）：11:16:08～11:17:27，73.6 秒，0 個請求，`status=success`。範圍 2004-02-01～2026-11-13，`events_read` 1,230,848；公告 36,270 則（其中補充更正 935）、43,303 列（全部 `inserted`），`subsidiary_not_written` 7,230。抽 50 則人工判讀，錯分 0 則。
- **v2 的 `--reapply`**（2026-12-08，`v1.2.108`，[回報 7493969568](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7493969568)）：03:40 起跑，81.6 秒，exit 0，0 個請求。`replaced_rule_versions` `{"management_change_v1": 43303}`；公告 41,814 則（其中補充更正 1,066）、51,710 列（`inserted` 9,348、`updated` 42,362、`removed` 941、`unchanged` 0），`subsidiary_not_written` 8,989、`capital_matter_not_written` 19。輸出的各欄、`by_year` 各年與 `change_hint` 分布，都和 #1355 以 2026-11-13 為止的 `events` 唯讀匯出離線算的預期相同（`events` 到 2026-11-13，沒有之後的新增）。表裡只有 `management_change_v2` 一個版本。

**v1 到 v2 的差異**（[#1355](https://github.com/YiCheng0608/stock-lab/issues/1355) AC-2，同一份 2004-02-01～2026-11-13 的唯讀匯出，v1、v2 的 `classify` 各算一次）：公告 36,270 → 41,814 則、列數 43,303 → 51,710 列。一列要兩條規則才變的兩邊各算：

| 變更 | 新增列 | 減少列 | 新寫進表的公告 | 不再寫的公告 |
| --- | --- | --- | --- | --- |
| 異動字詞在職稱前 | 4,794 | 0 | 4,654 | 0 |
| 清單外字詞（離職、卸任、更換、任命、委任、聘任、接任、調任、改派） | 3,434 | 0 | 3,161 | 0 |
| 合稱記兩列（含 `財會主管`） | 1,742 | 379 | 161 | 0 |
| 列舉不受 12 字截斷 | 1,349 | 0 | 484 | 0 |
| 近似職稱不算主職稱（含代理、暫代、副執行長） | 0 | 65 | 0 | 57 |
| 別家公司（孫公司、子行、母公司、代公告） | 0 | 333 | 0 | 322 |
| 股務、資本事項 | 0 | 15 | 0 | 15 |


**限制**：

- **主旨沒有新任與舊任者、異動原因與生效日**：只知道「哪一天、哪家公司、哪個職稱有異動公告」。`change_hint` 只在主旨自己寫了辭任、退休、新任等詞時才有，多數公告留空；不能把留空當成「到任」或「離職」。明細（`t05st01`）不抓，見 [DATA_SOURCES](../DATA_SOURCES.md#經理人異動)。
- **同一次異動可能有好幾則**：辭任與新任分兩天公告、補充或更正再發一則（`amendment`），都各自成列；事件研究要自己定合併的規則。
- **別家公司的主旨全部不收**：「本公司及轉投資子公司…」這種同時寫本公司的也排掉，量看 `subsidiary_with_own` 與 `subsidiary_by_word` 的 `with_own`（[#1324 決定](https://github.com/YiCheng0608/stock-lab/issues/1324#issuecomment-7456701049)）。
- **字面規則抓不到的代公告**：寫進表、主旨有「代」（不算代理、代表）的 39 則全部看過，8 則是替別家公司代發而規則沒抓到：公司名超過 25 字（「代轉投資公司嘉興淳敏電子有限公司及嘉興領鹿特種車輛有限公司公告董事長異動」）、動詞是「發布／發佈」（「國泰金控代陸家嘴國泰發布總經理異動事宜」），或寫成「代子司」「代子公告」。事件研究要排別家公司時再以主旨自己排（[決定 7484002732](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7484002732)）。
- **股務、資本字詞的主旨全部不收**：19 則裡 18 則是董事長決議或受權辦股務；少掉的真異動最多 1 則，例如 216207「撤銷原7/8公告本公司董事會選任新任董事長及…辦理現金增資發行…」（撤銷一則含新任董事長的公告）（[決定 7484344774](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7484344774)）。
- **選任、當選、推選不收**：主旨分不出連任和換人，集中在改選後的董事會（[決定 7483457745](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483457745)）。加進來會多 7,015 則、7,089 列（提問時的 v2 草稿口徑：第一個 commit `17f88833` 之前的工作樹，還沒有榮譽／名譽董事長與 `_NOT_BEFORE`；`events` 到 2026-11-13）；以最終的 v2 規則算是 6,188 則、6,248 列，幾乎全是董事長。主旨寫了「新任」的（「推選新任董事長」）照「異動字詞在職稱前」收。
- **事業部、事業群等的總經理、執行長記成公司職稱**：「公告本公司光電事業處總經理異動」「台新金控公告法人金融事業群執行長異動」都記成總經理、執行長，v1 起就是這個口徑。v2 的「字詞在職稱前」又多收了一批（「新任通路事業部總經理」）。主旨在職稱前緊接 `事業部|事業群|事業處|事業本部|事業單位|營運中心|分公司|區` 的，v2 寫進表 167 則，其中 v1 沒寫的 51 則（`events` 到 2026-11-13）。事件研究只要公司層級的經理人時要另外排。
- **全量重算看到的殘留錯分**（[#1356 review](https://github.com/YiCheng0608/stock-lab/pull/1356#issuecomment-7485468347)，量小、不改規則）：
  - 987895「本公司總經理任命股務室主任李勝仲先生兼任代理發言人一職」：記了總經理，漏了代理發言人（「任命」緊接在總經理後面，算總經理的）。
  - 1012327「董事長辦公室副總經理辭任」記成董事長、579972「執行長辦公室總經理辭職」記成執行長與總經理（是執行長辦公室的總經理）：`董事長辦公室`、`執行長辦公室` 不在 `NOT_ROLES`（「董事長室」「總經理室」在）。
  - 938873「發言人及代發言人變動」：「代發言人」被當成代理＋發言人（`ACTING`），沒有記代理發言人。
- **職稱值**：v2 沒有 `財會主管`；v1 的 381 列重寫後各變成財務主管、會計主管兩列（[決定 7483459062](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483459062)）。
- **只認列出的職稱與字詞**：副總經理、副執行長、公司治理主管、資訊安全長、財務長等不在清單的職稱不收（財務長常兼財務主管，但主旨只寫財務長的不收）；代理、暫代某職稱不算該職稱；主旨只寫「人事異動」而沒寫職稱的不收。
- **週末的公告**：和[股利與減資的董事會決議](#股利與減資的董事會決議1273)同一個缺口（2012 年 5 月起只在交易日查，週六與週日白天的公告原本不在 `events` 裡）。由 #1365 補 `events` 後重跑，見[週末與 2026-11-14 以後的重大訊息](#週末與-2026-11-14-以後的重大訊息1365)。

## 借券成交明細與費率（#1328）

研究 DB 的兩張表：證交所借券系統的逐筆借券成交（`securities_lending_trades`）與議借費率異動（`securities_lending_fee_changes`），讓「借券費率高低、議借比重、費率上升」這類假設登記得了。[借券賣出與當沖](#借券賣出與當沖1089)只有借券賣出的量，這裡是借券的成本。來源事實（端點、欄位、抽樣、限制）在 [DATA_SOURCES「借券費率」](../DATA_SOURCES.md#借券費率)，做法見 [#1326 決定](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460105996)第 1～4 項。正式 DB 只有 0061 建的空表，不寫入、daily 不抓；`securities_lending_daily` 不動。

| 表 | 一列是 | 欄位 | 來源（`source`） | 起日 |
| --- | --- | --- | --- | --- |
| `securities_lending_trades` | 回應的一列（一筆成交） | `trade_date`、`instrument_id`、`symbol`／`name`（原代號與名稱）、`trade_type`（`fixed` 定價／`auction` 競價／`negotiated` 議借）、`quantity`（成交數量，交易單位，存原值）、`fee_rate`（%）、`close_price`、`return_date`、`days`、`fee_changed`（`**`） | `twse_t13sa710`（TWSE `t13sa710`） | 2004-11-22 |
| `securities_lending_fee_changes` | 回應的一列（一次異動） | `trade_date`（成交日）、`change_date`（異動日）、`instrument_id`、`symbol`／`name`、`rate_after`、`rate_before`（%） | `twse_twtbcu`（TWSE `TWTBCU`） | 2014-06-30 起請求；實際從成交日 2016-09-30 起才有列 |

每列有 `source`、`data_as_of`（成交列是成交日，異動列是異動日）、`raw_payload_id`、`row_number`（在那份回應裡的第幾列）與 `collected_at`。

**命令**：[`worker.securities_lending_trades`](../../backend/worker/securities_lending_trades.py)，`securities-lending trades-backfill [--from YYYY-MM] [--to YYYY-MM] [--feed trades|fee-changes] [--force | --reapply] [--max-requests N]`。`--from` 未指定是 2004-11，`--to` 未指定是研究 DB 最後一根日 K 的月份；`--feed` 可重複，未指定兩個都跑。

- **一個月一個請求**：`t13sa710` 問 `startDate`＝該月 1 日（2004-11 是 22 日）、`endDate`＝月底，`tradeType` 空白；`TWTBCU` 同樣的區間（2014-06 從 30 日起），一律帶 `paging=-1`（頁面在伺服器端分頁，不帶只回前 10 列，[#1328 回報](https://github.com/YiCheng0608/stock-lab/issues/1328#issuecomment-7461214948)）。月底還沒過的月份只問到台北的昨天。早於各來源起日的月份不請求（輸出的 `not_published`）。每個回應存 raw（`source=twse`，`data_as_of` 是問的 `endDate`）。全歷史約 265＋150 個請求。
- **筆數上限的跡象就分送**（決定第 3 點）：`t13sa710` 的回應有下列任一種時，該月改依交易方式送 `F`、`C`、`N` 三個請求，存這三份、不存整月那份的列：`notes` 沒有「成交總筆數」或和列數不同、列數是 1,000 的倍數、列數 1,000 以上且和另一個已存的整月相同。分送的回應本身又有前兩種跡象，或混了別的交易方式，整月失敗。分送的月份列在輸出的 `split_months`（含跡象），請求數照實際計。`TWTBCU` 回應的 `total` 和列數不同就整月失敗。
- **不合併、不猜**：兩筆完全相同的成交（或異動）各存一列。缺值留空、不補零；最早幾筆的還券日空白存 NULL、天數 0 存 0。代號對 `instruments` 用 [`fund_holdings.Matcher`](../../backend/worker/fund_holdings.py) 的規則：成交日（異動列也用成交日）落在該代號 stock／ipo／ETF 日線區間的標的（前後 7 天內也算），排除[日線排除清單](#研究工具的日線排除清單)的 `code_reuse` 區間；對不到、對到兩個以上或落在 `code_reuse` 的，`instrument_id` 留空、原代號與名稱照存（輸出的 `unmatched`、`ambiguous`、`code_reuse`），不建標的。成交日晚於研究 DB 最後一根日 K 加 7 天的列不比對（那幾天任何標的都還沒有日 K），`instrument_id` 留空、另計 `after_last_bar`，不算進 `unmatched`；日 K 延長後用 `--reapply` 補對應（0 個請求）。
- **接續與冪等**：每個來源與月份一筆 `run_type=securities_lending_month` 的 manifest（`request_key` `securities_lending:<feed>:<YYYY-MM>`，`metadata_json` 記問的起訖、`split`、`raw_payload_ids` 與各項計數），一個 commit，中斷後重跑就是續跑。已成功且問到月底的月份不再請求（`done_before`）；只問到月中的月份（跑的當月）下次再問。重跑寫入 0 列、0 個請求。
  - `--force`：範圍內的月份全部重問。`TWTBCU` 依成交日篩選，同一個成交月之後還會多出新的異動（例：2023-01-31 成交、2023-03-01 異動），更新近期月份時用 `--force --feed fee-changes --from <幾個月前>`；內容沒變的回應指向原本的 raw，`changed 0`。
  - `--reapply`：不送請求，已成功的月份改讀 manifest 記的 raw 重寫（解析或標的對應改了之後用；0061 降級再升回時表是空的，也用它重建），沒有差異時 `changed 0`。和 `--force` 不能同時用。
  - `--max-requests N`（N ≥ 1）：每個月開始前檢查，到了就停（`aborted`）；分送的月份一次要 4 個請求，所以最多比 N 多 3 個。
- **失敗不寫**：請求失敗、`stat` 不是 OK、欄名（依序）不同、標題的日期不是問的區間、列長不對、成交日不在問的區間、值讀不懂或是負數、交易方式不是定價／競價／議借、費率異動不是空白或 `**`，整月失敗、不寫任何列（已存的列不動），回應照樣存 raw（manifest 的 `failed_raw_payload_ids`），下次重跑再問。同一來源連續 5 個月讀不懂就停那個來源（`stopped`），連續 5 個請求失敗就停整個命令（`aborted`），`--max-requests` 到了也停（`aborted`），都是 `partial`、exit 2。
- **請求間隔**：同 host 至少 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，命令自己等。和其他上市回補（`www.twse.com.tw`）不同時跑，開跑前看 `docker ps`。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不送請求、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。

**可得時點**：

- **成交**：頁面沒寫公布時間，研究用保守的 **D 日成交 D+1 起才知道**（訊號日 T 只用 `trade_date < T` 的成交）。
- **費率**：`fee_rate` 是**抓取當下**的費率（`collected_at`），不是成交當時的。`fee_changed` 的列成交後改過費率，研究時 T 日看得到的費率要用 `securities_lending_fee_changes` 還原：只取 **`change_date < T`** 的異動，取其中最後一次的 `rate_after`；T 之前沒有異動時是第一次異動的 `rate_before`。異動列沒有對到哪一筆成交，只有成交日與代號，同一天同一檔有好幾筆議借時分不出是哪一筆。`t13sa710` 的 `**` 與 `TWTBCU` 的異動都從成交日 2016-09-30 起才有，標 `**` 的成交列都找得到同成交日、同代號的異動（實跑找不到的 0 列）。
- **異動**：異動日當天申報、之後生效，用 `change_date < T`。

**輸出**：一個 JSON。`from`、`to`、`requests`、`aborted`、`changed`、`duration_seconds`；`feeds` 下各來源的 `months`、`not_published`、`done_before`、`requested`、`reapplied`、`not_reapplied`（`--reapply` 時沒有成功過的月份）、`split_months`、`success`、`failed`、`failed_months`（各前 200 個：月份與訊息）、`stopped`、`not_asked_after_stop`、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`unmatched`／`ambiguous`／`code_reuse`／`after_last_bar`、`trade_types`（各交易方式的列數）、`fee_changed`。每個月的 `unmatched_codes`（代號與列數）、`nulls`（各欄留空的列數）記在 manifest 的 `metadata_json`。每 12 個月在 stderr 印一行進度。回報各年、各交易方式與對不到的代號以表的 SQL 為準，例如：

```sql
-- 各年、各交易方式的成交列數與標 ** 的列數
select strftime('%Y', trade_date), trade_type, count(*), sum(fee_changed)
from securities_lending_trades group by 1, 2;
-- 對不到 instruments 的代號（最後一根日 K 之後的成交不算）
select symbol, name, count(*), min(trade_date), max(trade_date)
from securities_lending_trades
where instrument_id is null and trade_date <= (select max(trading_date) from market_bars)
group by 1 order by 3 desc;
-- 2014-06-30 起標 ** 的列，在 TWTBCU 找不到同成交日、同代號異動的
select t.trade_date, t.symbol, count(*)
from securities_lending_trades t
where t.fee_changed and t.trade_date >= '2014-06-30'
  and not exists (select 1 from securities_lending_fee_changes c
                  where c.trade_date = t.trade_date and c.symbol = t.symbol)
group by 1, 2;
```

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1328 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用（實跑 raw 成交 149.8 MB＋異動 33.9 MB、DB 估約 0.2 GB）；不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1328-lending "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli securities-lending trades-backfill > /data/logs/securities-lending.json 2> /data/logs/securities-lending.err; echo $? > /data/logs/securities-lending.exit'
# 進度：每個來源與月份一筆 manifest
docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \
  python -B tools/research/read_db.py --sql - <<'SQL'
select source, status, count(*), max(run_date) from ingestion_runs where run_type='securities_lending_month' group by 1, 2;
SQL
# 有失敗（exit 2）時：同一個命令再跑一次，只重問失敗與沒跑到的月份
```

**實跑**（2026-12-07，`v1.2.106`，[回報 7479806457](https://github.com/YiCheng0608/stock-lab/issues/1328#issuecomment-7479806457)）：

- **耗時**：全範圍、兩個來源，18:26 結束，exit 0，`status: success`；3,359 秒，其中約 1,250 秒是命令自己在 18:00 前後 10 分鐘停送。424 個請求。
- **結果**：

| 來源 | 月份 | 請求 | 成功 | 失敗 | 列數 | 分送的月份 | raw |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `t13sa710` 成交 | 265（2004-11～2026-11） | 274 | 265 | 0 | 1,616,390 | 2015-09（6,000 列，1,000 的倍數）、2015-11（6,008，和另一月相同）、2021-12（6,595，同上） | 268 份、149.8 MB |
| `TWTBCU` 異動 | 150（2014-06～2026-11） | 150 | 150 | 0 | 472,773 | — | 123 份、33.9 MB |

- **`TWTBCU` 從成交日 2016-09-30 起才有列**：2014-06～2016-08 這 27 個月都回 `stat OK`、`total 0`（頁面寫「自 103 年 06 月 30 日起提供」），manifest 記 0 列。`t13sa710` 的 `**` 也從 2016-09-30 起，之前 0 列。標 `**` 的成交 80,008 列，以同成交日、同代號找 `TWTBCU` 異動，找不到的 0 列。
- **成交的交易方式**：定價 8、競價 367,309、議借 1,249,073 列。每個月都有成交列（2004-11-22～2026-11-30，缺 0 個月）。
- **對不到 `instruments`**：`unmatched` 332 列。研究 DB 最後一根日 K（2026-11-13）以前 17 個代號、325 列：上櫃股在研究 DB 有日線以前的成交（例如 5346 力晶 212 列，2005-01～2007-04）、4904 遠傳上市前的 2 列，以及特別股（2887I）與存託憑證（9188、912398、9151、9101、911609）。另有日 K 之後 7 天內 7 列（2887I 1、3714 6）。2026-11-14 以後的 13,161 列還沒有日 K，不算對不到，日 K 延長後用 `--reapply` 補對應。`ambiguous`、`code_reuse` 都是 0。

**限制**：

- **只有證交所借券系統**（定價、競價、議借）的成交，不含券商、證金的借券；有借券賣出的股票比有成交的多（[DATA_SOURCES](../DATA_SOURCES.md#借券費率)）。
- **成交數量是交易單位**，存原值，不換成股。
- **費率有前視**：見上面「可得時點」；直接用 `fee_rate` 研究 `fee_changed` 的列會用到成交後才知道的費率。
- **沒有彙總**：每日、每檔的量與量加權費率不存，研究工具要用時從逐筆彙總（決定第 3 點）；研究工具還沒讀這兩張表，等登記用到它的假設時再定。

## 期交所期貨、選擇權每日行情（#1333）

研究 DB 的三張表：股票期貨逐檔逐日（`stock_futures_daily`）、選擇權每個商品每日的買賣權摘要（`option_daily_summary`），以及契約代號對標的（`taifex_contracts`），讓「股票期貨的基差、未沖銷增減」「P/C 比、TXO 未沖銷」這類假設登記得了。來源事實（端點、欄位、條款、限制）在 [DATA_SOURCES「期交所期貨、選擇權每日行情與大額交易人」](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)，做法見 [#1315 決定](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452077903)第 1、3、5 項。正式 DB 只有 0063 建的空表，不寫入、daily 不抓；TX 近月仍在 `market_bars`（[台指期](../DATA_SOURCES.md#台指期)），不動。

| 表 | 一列是 | 欄位 | 起日 |
| --- | --- | --- | --- |
| `stock_futures_daily` | 一個股票（或 ETF）期貨契約代號的一個交易日，只有一般交易時段 | `trade_date`、`contract`（期交所代號，例如 `CDF`；調整後的契約 `CD1` 自成一列）、`instrument_id`、`near_month`（`YYYYMM`）、近月的 `open`／`high`／`low`／`close`／`settlement_price`、全部月份合計的 `volume`／`open_interest`（口） | 2010-01-25 |
| `option_daily_summary` | 一個選擇權商品的一個交易日，只有一般交易時段 | `trade_date`、`product`（`TXO`、個股選擇權 `CDO`、其他指數選擇權）、`instrument_id`（個股選擇權）、`call_volume`／`put_volume`、`call_open_interest`／`put_open_interest`（全部履約價與月份合計，口） | TXO 2001-12-24、個股 2003-01-20 |
| `taifex_contracts` | 一個代號（`kind`＋`contract`） | `category`（`stock`／`index`）、`underlying_code`（前兩碼）、`symbol`、`name`、`instrument_id`、`basis`（對照依據）、`first_date`／`last_date`（表裡第一與最後一個交易日）、`raw_payload_id`（給出代號或名稱的 raw） | — |

前兩張表每列有 `source=taifex_web`、`data_as_of`（交易日）、`raw_payload_id`、`collected_at`；缺值留空、不補零。

**命令**：[`worker.taifex_daily`](../../backend/worker/taifex_daily.py)，`taifex-daily backfill [--from YYYY-MM] [--to YYYY-MM] [--feed lists|futures|options|large-trader-futures|large-trader-options] [--reapply] [--max-requests N]`。`--from` 未指定是各來源最早，`--to` 未指定是台北昨天的月份；`--feed` 可重複，未指定五個都跑。

- **五個來源、一個程序**（同 host 間隔 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，命令自己等）：
  - `lists`：OpenAPI `SSFLists`、`SSOLists`，2 個請求，成功過就不再問（raw `source=taifex`）。
  - `futures`：`futDataDown`。今年以前每年一個年度檔（`down_type=2&his_year=YYYY`，1998～），今年逐月（`down_type=1&commodity_id=all`，問到台北的昨天）。曾經逐月存過的年份（今年過完之後的今年）不再問年度檔，續用逐月。
  - `options`：`optDataDown`，同上（2001～）。
  - `large-trader-futures`、`large-trader-options`：`dlLargeTraderFutDown`／`dlLargeTraderOptDown`，一季一個請求（2004-07-01 起）。這裡**只讀商品名稱**（給契約對標的用）；部位由 `taifex-daily large-traders` 從已存的 raw 讀，0 個請求（[#1336](#期交所大額交易人未沖銷部位1336)）。
  - 全歷史約 259 個請求：年度檔期貨 28＋選擇權 25、2026 年逐月 12＋12、大額交易人 90＋90、清單 2。
- **raw**：每個回應照原樣存（raw `source=taifex_web`，endpoint 帶 form，`data_as_of` 是問的最後一天）。年度檔是 zip，存成 `<sha256>.zip`；CSV（逐月、大額交易人）與 HTML 錯誤頁存成 JSON（form 與 base64 的原始位元組），不是 cp950 也存得下。年度 zip 約 350 MB，大額交易人 CSV 約 450 MB（base64 後約 600 MB），合計約 1 GB；DB 約 0.2 GB（股票期貨約 90 萬列、選擇權約 30 萬列）。
- **讀法**：cp950 CSV，**欄位依名稱讀**：表頭有不認得或重複的欄名、少了要用的欄、列長和表頭不同（下面列出的版面除外）、日期讀不懂或不在問的區間、交易時段不是一般／盤後、買賣權不是買權／賣權、到期月份不是 `YYYYMM`／`YYYYMMWn`／`YYYYMMFn`／價差，**整個單位失敗、不寫任何列**，回應照存（manifest 的 `failed_raw_payload_ids`）。實測過的版面：期貨 16 欄（1998、2010）、17 欄（2016）、19 欄（2017、2023、逐月下載），選擇權 16 欄（2003、2010）、17 欄（2016）、20 欄（2023、2025 的 1～11 月檔）、21 欄（2025 的 12 月檔、2026 逐月）；19、20 欄的資料列尾端多一格空白（2017 期貨年度檔除外：列是 18 或 19 格，沒有尾端空白），2023 年度檔最後有一列 DOS 結尾字元，大額交易人檔最後有三列註記，都接受。另有三種只照下面的條件放行，其他情況照舊整份失敗（[#1375](https://github.com/YiCheng0608/stock-lab/issues/1375)）：**2016 期貨年度檔**的價差列少最後一格，略過（價差本來就不用）；**表頭以「價差對單式委託成交量」結尾的期貨檔**（2017、2023 年度檔與逐月下載）只有價差列填這一格，表頭最後一欄是這個名稱時，一般月份與週別的列少這一格就當空白讀（2017 年度檔的這些列都是 18 格）；**選擇權 2025 年度檔與 2026 逐月**的表頭尾端多一個空欄名，只去掉尾端這一個（中間或去掉後仍有空欄名就失敗），2025 的 12 月檔與 2026 逐月另多一欄「契約到期日」（例如 `20260121`，認得、不存），資料列 21 格、沒有尾端空白。週五到期的週別 `YYYYMMFn`（選擇權 2025 年起，例如 `202507F2`）和 `YYYYMMWn` 一樣當週契約，期貨、選擇權都是：選擇權加進買賣權的量與未沖銷，期貨加進量與未沖銷、不當近月（現有的期貨資料沒有這種月份）；其他字母仍失敗。各單位的欄數（去掉尾端空欄名之後）記在 manifest 的 `members`。
- **股票期貨**：契約代號是兩個大寫字母加 `F` 或一個數字（調整後的契約），而且不在 `NON_STOCK_FUTURES`（指數、利率、債券、商品、匯率期貨，例如 `XIF`、`SXF`、`ZEF`）。TX、MTX 這類不是三碼的代號本來就不符。其餘代號不寫，逐代號計在 manifest 的 `other_codes`。
  - **近月**：當天列出的單月契約（`YYYYMM`）裡到期月份最早的一個，價差與週契約不算。最後交易日當天到期的月份還在交易，那天它仍是近月，隔天才換下一個月（和 TX 在 `market_bars` 的換月規則不同：TX 在第三個週三起就算次月）。當天只有週契約時不寫，記在 `no_near_month`。
  - **價格**：近月那一列的開高低收與結算價；`-` 或 0（舊檔無成交時寫 0）存 NULL。
  - **量**：全部單月與週契約的成交量、未沖銷相加；價差列與盤後列不算；`-` 不加，全部是 `-` 時存 NULL。**舊年度檔（2015 以前）無成交的月份成交量寫 `-`，逐月下載寫 `0`**，所以同一天兩種來源一個是 NULL、一個是 0（2010-01 實測 165 列有 14 列如此，其餘相同）。
- **選擇權**：每個商品（`契約`）每天一列，全部履約價與月份（含週選）的買權、賣權各自相加，盤後列不算；逐履約價不進 DB。
- **契約對標的**（每次跑完都由已存的 raw 重建，0 個請求）：
  - 股票類的代號（期貨同上；選擇權是兩個字母加一個字母，不在 `NON_STOCK_OPTIONS`，例如 `TXO`、`TEO`）取前兩碼當標的代碼（期貨與選擇權共用，`CA`＝南亞）。大額交易人檔以整個代號列出的商品（`XIF`、`TXO`）與 `TX`、`TE`、`TF` 算指數類（`category=index`，`basis=index`）；股票期貨表裡的代號被認成指數類時列在輸出的 `index_in_stock_table`。
  - 前兩碼在最近一次成功的 `SSFLists`／`SSOLists`：用它的 `StockCode`（`basis=ssf_list`／`sso_list`；兩份前兩碼相同時以期貨的為準，#1315 核對過沒有矛盾）。
  - 不在清單：取大額交易人檔裡同前兩碼、出現期間和同前兩碼的全部期貨與選擇權契約（含調整後的契約）的交易期間重疊（前後 7 天內）的商品名稱，去掉空白、`-已下市`、結尾的「期貨」、開頭的「小型」與 `*` 之後，對研究 DB stock／ipo／ETF 的名稱；日線期間也和契約重疊的標的只有一個代號時採用（`large_trader_name`），兩個以上是 `ambiguous`，沒有是 `unmatched`，`symbol` 留空、`name` 留原名稱，不猜。
  - 每一列日資料的 `instrument_id` 是該代號在那天的標的（[`fund_holdings.Matcher`](../../backend/worker/fund_holdings.py)：日線區間前後 7 天內、排除 `code_reuse` 區間）；晚於研究 DB 最後一根日 K 加 7 天的列不比對（`after_last_bar`），日 K 延長後下一次跑會補上。
  - 改名的公司（例如光磊→台亞、F-TPK→TPK-KY）用大額交易人檔的舊名稱對不到現在的名稱，現行清單有就以清單為準；2003-01～2004-06 的個股選擇權（`AAO`…）在大額交易人檔開始前，只有同前兩碼的名稱在 2004-07 之後還出現、而契約也交易到那時才對得到。
- **接續與冪等**：每個來源與單位一筆 `run_type=taifex_daily_unit` 的 manifest（`request_key` `taifex_daily:<feed>:<2010|2026-03|2004Q3|lists>`，`metadata_json` 記問的起訖、`raw_payload_ids`、`members`、各項計數；大額交易人另記 `names`），一個 commit，中斷後重跑就是續跑。已成功且問到自然終點（月底、年底、季底）的單位不再請求（`done_before`）。只問到台北昨天的單位每次重跑都再問：預設範圍（`--to` 不給）下是期貨、選擇權的當月與兩個大額交易人的當季，共 4 個請求。同一天重跑這 4 個回應相同，寫入 0 列；隔天重跑問到的終點不同、存成新的 raw，當月各列的 `raw_payload_id` 改成新的、記成 `updated`（新的交易日則 `inserted`）。**驗冪等**：`--to` 給上一季以前的月份（全部單位都已到自然終點），重跑是 0 個請求、寫入 0 列、契約對照 `contracts_unchanged`；或同一天重跑，是 4 個請求、寫入 0 列。
  - `--reapply`：不送請求，已成功的單位改讀 manifest 記的 raw 重寫（解析改了之後用；0063 降級再升回時表是空的，也用它重建），沒有差異時 `changed 0`。
  - `--max-requests N`（N ≥ 1）：每個單位開始前檢查，到了就停（`aborted`）；`lists` 一次 2 個請求，所以最多比 N 多 1 個。
- **停止**：同一來源連續 5 個單位讀不懂就停那個來源（`stopped`），連續 5 個請求失敗就停整個命令（`aborted`）；都是 `partial`、exit 2。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不送請求、不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。

**可得時點**：D 日的行情以 **D+1 開盤起**可用（訊號日 T 只用 `trade_date < T` 的列）。期交所分兩階段揭示（13:45 收盤商品的未沖銷揭示後、16:15 收盤商品揭示後），實際上架時間沒有公布（[DATA_SOURCES](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)）。

**輸出**：一個 JSON。`from`、`to`、`requests`、`aborted`、`changed`（各來源寫入的列加契約對照與 `instrument_id` 的變動）、`duration_seconds`；`feeds` 下各來源的 `units`、`done_before`、`requested`、`reapplied`、`not_reapplied`、`success`、`failed`、`failed_units`（各前 300 個：單位與訊息）、`stopped`、`not_asked_after_stop`、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`after_hours_rows`、`spread_rows`、`no_near_month`、`columns`（各欄數的檔數）；`contracts` 下有 `contracts_inserted`／`updated`／`removed`／`unchanged`、各 `kind` 各 `basis` 的代號數、`rows`（各 `kind:比對結果` 的列數）、`unmatched_contracts`（前 300 個股票類對不到的代號：起訖、列數、名稱）、`index_in_stock_table`。每 10 個單位在 stderr 印一行進度。回報以表的 SQL 為準，例如：

```sql
-- 各年的列數與標的數（AC-2）
select strftime('%Y', trade_date), count(*), count(distinct contract),
       count(distinct instrument_id) from stock_futures_daily group by 1;
-- 股票類對不到標的的代號（逐代號）
select kind, contract, basis, name, first_date, last_date from taifex_contracts
where category = 'stock' and symbol is null order by kind, first_date;
-- TXO 某月逐日的買賣權成交量與未沖銷（和 dlPcRatioDown 比）
select trade_date, call_volume, put_volume, call_open_interest, put_open_interest
from option_daily_summary where product = 'TXO'
  and trade_date between '2016-06-01' and '2016-06-30' order by 1;
```

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1333 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用（raw 約 1 GB、DB 約 0.2 GB）；不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1333-taifex "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli taifex-daily backfill > /data/logs/taifex-daily.json 2> /data/logs/taifex-daily.err; echo $? > /data/logs/taifex-daily.exit'
# 進度：每個來源與單位一筆 manifest
docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \
  python -B tools/research/read_db.py --sql - <<'SQL'
select source, status, count(*) from ingestion_runs where run_type='taifex_daily_unit' group by 1, 2;
SQL
# 有失敗（exit 2）時：同一個命令再跑一次，只重問失敗與沒跑到的單位
```

**實跑**（2026-12-08，[#1333](https://github.com/YiCheng0608/stock-lab/issues/1333)；上面的同一個命令跑兩次）：

- **第一次**（image `stock-lab-backend:v1.2.108`，[回報 7507059875](https://github.com/YiCheng0608/stock-lab/issues/1333#issuecomment-7507059875)）：12:53～13:22，251 個請求、1,757.6 秒，raw 970.8 MiB（年度 zip 53 份 308.5 MiB、CSV／HTML 的 JSON 196 份 662.3 MiB、清單 2 份）。exit 2、`status: partial`：期貨 2017 年度檔、選擇權 2025 年度檔與 2026-01～04 逐月，共 6 個單位讀不懂；選擇權連續 5 個失敗後 `stopped`，2026-05～12 的 8 個月沒問。[#1375](https://github.com/YiCheng0608/stock-lab/issues/1375) 修好讀法（上面「讀法」放行的版面）。
- **重跑**（含 #1375 的研究用 image `t1333-backend:a4114513`，不加 `--reapply`，[回報 7508767819](https://github.com/YiCheng0608/stock-lab/issues/1333#issuecomment-7508767819)）：17 個請求、307.0 秒，新的 raw 8 份 209.6 MiB；exit 0、`status: success`。
  - 只問沒完成與當月、當季的單位：期貨 2 個（2017、2026-12）新增 49,631 列，選擇權 13 個（2025、2026-01～12）新增 22,903 列，兩個大額交易人各 1 個（當季）。
  - 每個單位最新一次都是 `success`（`futures` 40、`options` 37、兩個大額交易人各 90、`lists` 1），沒有讀不懂的檔。
  - 契約對照：新增 2 個代號、更新 106 個（起訖日）、不變 845 個。
- **兩表**（重跑後）：
  - `stock_futures_daily`：2010-01-25～2026-12-07，989,474 列。
  - `option_daily_summary`：TXO 從 2001-12-24、個股選擇權從 2003-01-20 起，到 2026-12-07，289,362 列。
- **股票類對不到標的的代號**：17 個，兩次逐代號比對沒有增減。前幾組是之後改過名的公司（上面「改名的公司」那一點），兩檔滬深 ETF 研究 DB 沒有對得上的標的；照設計留空、不猜。
  - 期貨 9 個：`FJF` 中橡、`FPF`／`FP1` 三陽、`JYF` 輔祥、`KZF` 大榮、`LAF`／`LA1` 三商行（2011～2015）；`NZF` 寶滬深 ETF、`OCF` FH 滬深 ETF（2014～2023）。
  - 選擇權 8 個：`ARO`／`ARA` 台新金、`AVO`／`AVA` 遠紡、`BCO`／`BCA` 南科（2004～2009）；`NZO`、`OCO`（2015～2023）。
- **`after_last_bar`**：研究 DB 的日 K 到 2026-11-13，之後的列不比對（期貨 3,817 列、重跑新增的選擇權列 352 列），日 K 延長後再跑就補上。

**限制**：

- **母體小**：有股票期貨的只有約 230 檔，2010 年 39 檔；個股選擇權稀疏，只存摘要（[DATA_SOURCES](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)）。
- **一個標的可以有好幾個代號**：標準、小型（`QE`＝小型國巨）與調整後的契約各自一列，研究時依 `instrument_id` 自己選。
- **和 P/C 表不同的地方**：`option_daily_summary` 只有一般交易時段、未沖銷含當天到期的契約；期交所 `dlPcRatioDown` 的成交量含盤後、結算日的未沖銷不含當天到期的契約（見 DATA_SOURCES）。
- 研究工具還沒讀這三張表，等登記用到它的假設時再定。

## 期交所大額交易人未沖銷部位（#1336）

研究 DB 的 `large_trader_positions`：期貨、選擇權每個商品每天的前五大、前十大交易人買賣方部位與全市場未沖銷，含逐檔股票期貨與個股選擇權，讓「大額交易人多空集中度」「特定法人淨部位」這類假設登記得了。來源事實在 [DATA_SOURCES「期交所期貨、選擇權每日行情與大額交易人」](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)，存法見 [#1315 決定](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452077903)第 4 項。原檔是 [#1333](#期交所期貨選擇權每日行情1333) 的 `taifex-daily backfill` 存的 raw，本命令**不送請求**。正式 DB 只有 0064 建的空表，不寫入、daily 不抓。

| 欄位 | 內容 |
| --- | --- |
| `trade_date` | 日期 |
| `kind` | `futures`／`options` |
| `product` | 期交所的商品代號，照原檔：股票類是兩個字母（`CD`，期貨與選擇權共用），指數類是 `TX`、`TE`、`TF` 或整個代號（`XIF`、`TXO`） |
| `name` | 商品名稱原文（去掉頭尾空白；已下市的帶「-已下市」） |
| `instrument_id` | 股票類商品在那天的標的（見下）；指數類與對不到的留空 |
| `call_put` | 選擇權 `call`／`put`；期貨是空字串 |
| `expiry`、`expiry_kind` | `999999`（`all`，全部月份合計）；週契約列（`week`）：2022-11-09 起 `666666`，之前是那一個週別（`201606W2`） |
| `trader_type` | `0` 全部大額交易人、`1` 其中的特定法人 |
| `top5_buy`／`top5_sell`、`top10_buy`／`top10_sell` | 前五大、前十大交易人的買方、賣方部位（口） |
| `market_open_interest` | 全市場未沖銷部位數（口） |

每列另有 `source=taifex_web`、`data_as_of`（日期）、`raw_payload_id`、`collected_at`；鍵是日期＋`kind`＋`product`＋`call_put`＋`expiry`＋`trader_type`＋`source`。原檔的 `-` 存 NULL，不補零。

**命令**：[`worker.large_traders`](../../backend/worker/large_traders.py)，`taifex-daily large-traders [--from YYYY-MM] [--to YYYY-MM] [--feed large-trader-futures|large-trader-options]`。`--from` 未指定是 2004-07，`--to` 未指定是台北昨天的月份；`--feed` 可重複，未指定兩個都讀。

- **讀哪份 raw**：每一季讀 #1333 那一季成功的單位（manifest `request_key` `taifex_daily:large-trader-futures:<2004Q3>` 等）記的 raw，日期必須在它問的起訖內。某一季沒有成功的單位就列在 `missing`、不寫，也不自己送請求；輸出的 `hint` 提示先跑 `taifex-daily backfill --feed large-trader-…`。
- **讀法**：cp950 CSV，表頭要和該來源的 10 欄（期貨）或 11 欄（選擇權）**完全相同**；最後三列註記接受（同 #1333）。列長不同、日期讀不懂或不在那一季、買賣權不是買權／賣權、交易人類別不是 0／1、到期月份不是 `999999`／`666666`／`YYYYMM`／`YYYYMMWn`／`-`、數字讀不懂、同一個鍵出現兩次，**整季失敗、不寫**，列在 `failed_units`；其他季照寫。
- **哪些列**：只存 `999999` 與週契約列，交易人類別 0、1 都存；近月（`YYYYMM`）的列不存、計在 `near_month_rows`；沒有週契約的日子那一整列 `-`（到期月份、類別與五個數字都是 `-`；選擇權的買賣權可以是買權、賣權或 `-`）不存、計在 `no_weekly_rows`、日期與商品列在 `no_weekly_days`，`-` 列有數字就整季失敗。同一天同商品若有兩個週別列（兩個週契約同時在交易），兩列都存（鍵含 `expiry`），不合併、不挑一個；evidence 的 2016-06～08 檔每天最多一個週別。
- **對標的**：股票類商品（兩個字母，不是 `TX`、`TE`、`TF`）用 `taifex_contracts` 裡同前兩碼的股票類契約的 `symbol`，再以 [`fund_holdings.Matcher`](../../backend/worker/fund_holdings.py) 取那天的標的（日線區間前後 7 天內、排除 `code_reuse`）。前兩碼不在 `taifex_contracts`（`no_contract`）或那些契約沒有 `symbol`（`unmatched_contract`）時留空，逐代號列在 `unmatched_products`；晚於研究 DB 最後一根日 K 加 7 天的列不比對（`after_last_bar`，只計數），日 K 延長或 `taifex-daily backfill` 重建契約對照之後再跑一次就會補上。
- **冪等**：每一季把該季、該來源的列改成讀到的列（新增、改值、刪掉原檔已沒有的），一季一個 commit。重跑寫入 0 列、全部 `unchanged`；#1333 重問當季之後，當季各列的 `raw_payload_id` 改成新的（`updated`）。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。缺表、未知的 `--feed`、`--to` 早於 `--from` 也是 `refused`。有 `missing` 或失敗的季是 `partial`、exit 2。

**可得時點**：同 #1333，D 日的資料以 **D+1 開盤起**可用（訊號日 T 只用 `trade_date < T` 的列）。期交所實際上架時間沒有公布、也沒有實測（[DATA_SOURCES](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)）。

**輸出**：一個 JSON。`from`、`to`、`requests`（一律 0）、`changed`、`duration_seconds`；`feeds` 下各來源的 `units`、`read`、`missing`（季）、`hint`、`failed`、`failed_units`（前 300 個：季與訊息）、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`near_month_rows`、`no_weekly_rows`、`no_weekly_days`（前 300 個「日期 商品［買賣權］」）、`no_weekly_day_count`（全部個數）與 `no_weekly_days_truncated`（超過 300 個時 `true`）；`instruments`（各 `kind:比對結果` 的列數）；`unmatched_products`（每個對不到的股票類代號：起訖、列數、各原因的列數、名稱）。每 10 季在 stderr 印一行進度。回報以表的 SQL 為準，例如：

```sql
-- 各年的列數與商品數，all 與 week 分開（AC-2）
select strftime('%Y', trade_date), kind, expiry_kind, count(*), count(distinct product)
from large_trader_positions group by 1, 2, 3;
-- 對不到標的的股票類代號（逐代號）
select kind, product, min(trade_date), max(trade_date), count(*), max(name)
from large_trader_positions
where length(product) = 2 and product not in ('TX', 'TE', 'TF') and instrument_id is null
group by 1, 2 order by 1, 2;
-- 某段期間的股票類代號數（和 #1315 回報比）
select count(distinct product) from large_trader_positions
where kind = 'futures' and length(product) = 2 and product not in ('TX', 'TE', 'TF')
  and trade_date between '2016-06-01' and '2016-08-31';
```

**跑法**（在 #1333 的 `taifex-daily backfill` 跑完大額交易人兩個來源之後；研究 volume 同時只有一個寫入者；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1336 的 backend image；R 同「跑一批」。先 docker ps，不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1336-large-traders --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli taifex-daily large-traders > /data/logs/large-traders.json 2> /data/logs/large-traders.err; echo $? > /data/logs/large-traders.exit'
# 驗冪等：同一行再跑一次，changed 0、全部 unchanged
```

**實跑**（2026-12-08，image `stock-lab-backend:v1.2.108`，[#1336 回報 7507905249](https://github.com/YiCheng0608/stock-lab/issues/1336#issuecomment-7507905249)）：

- **全歷史**：`research-1336-large-traders`，範圍 `2004-07`～`2026-12`，exit 0、`status: success`、`requests` 0、320.7 秒，`changed` 3,076,706。兩個來源各 90 季都讀到，`missing` 0、讀不懂的季 0。
- **冪等**：同一行再跑一次，exit 0、225.9 秒、`changed` 0；`inserted`／`updated`／`removed` 都是 0。
- **覆蓋**：期貨 2,011,154 列、選擇權 1,078,464 列，都是 2004-07-01～2026-12-07（估計約 200 萬列，實際約 309 萬列）。不存的近月列（`near_month_rows`）期貨 2,005,710、選擇權 1,060,608；沒有週契約的 `-` 列（`no_weekly_rows`）期貨 1,084、選擇權 2,332。
- **對標的**（列數）：

| | 期貨 | 選擇權 |
| --- | ---: | ---: |
| `matched` | 1,813,684 | 911,960 |
| `index` | 173,290 | 131,940 |
| `unmatched_contract` | 16,694 | 29,164 |
| `unmatched` | 314 | 576 |
| `no_contract` | — | 3,108 |
| `after_last_bar` | 7,172 | 1,716 |

- **`unmatched_products` 的三種原因**（範圍到 2026-11-20；之後的列是 `after_last_bar`，研究 DB 日 K 到 2026-11-13）：
  - `unmatched_contract`：`taifex_contracts` 裡那些契約沒有 `symbol`（[#1333 實跑](#期交所期貨選擇權每日行情1333)的 17 個代號）。期貨 `FJ`、`FP`、`JY`、`KZ`、`LA`、`NZ`、`OC`，選擇權 `AR`、`AV`、`BC`、`NZ`、`OC`。
  - `unmatched`：股票最後一根日 K 加 7 天之後，期貨還在交易到最後結算，`Matcher` 的前後 7 天照設計留空，不是對照錯。期貨 `CT`、`DR`、`DT`、`DU`、`MC`、`NM`、`QB`，選擇權 `CT`、`DR`、`DT`、`DU`。
  - `no_contract`：選擇權 `TG` 黃金 2009-01-19～2012-03-06（3,108 列）：商品選擇權，兩個字母被當成股票類，本來就沒有標的。
- **#1333 重跑之後再跑一次**（契約對照新增 2 個代號，[#1333 回報 7508767819](https://github.com/YiCheng0608/stock-lab/issues/1333#issuecomment-7508767819)）：0 個請求、235.4 秒，exit 0；期貨、選擇權全部 `unchanged`、`changed` 0，新增的代號不影響這張表。

開發時用 #1315 的 evidence 原檔試讀（容器內唯讀，0 個請求）：期貨 7 份（起月 2004-07、2004-10、2005-01、2007-01、2010-01、2016-06、2023-06）、選擇權 4 份（2004-07、2005-01、2007-01、2010-01）都讀得懂；股票類代號 2010-01 34 個、2016-06～08 234 個、2023-06～08 263 個，和 [#1315 回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481)相同。估計全歷史約 200 萬列（期貨 2016-06～08 存 30,000 列、2023-06～08 35,702 列，選擇權每季約 3,000～4,000 列）。

**限制**（照來源存，不改值）：

- **2008-12-17 起，最後結算日揭露的未沖銷不含當月到期的商品**：結算日的 `999999` 少了當天到期的月份，前後兩天的部位不能直接相減。
- **2022-11-09 起週契約的統計範圍改變**：之前的 `week` 列是**單一週別**（`YYYYMMWn`，沒有週契約的日子沒有列），之後的 `666666` 是**全部週契約合計**，兩段不能直接相比，要分段用；值照存、不改。
- **母體小**：股票類商品同股票期貨（約 230 檔，2010-01 只有 34 檔）與個股選擇權（約 40 檔）；2010-01-25（股票期貨上市）以前的股票類只有個股選擇權（[DATA_SOURCES](../DATA_SOURCES.md#期交所期貨選擇權每日行情與大額交易人)）。
- 研究工具還沒讀這張表，等登記用到它的假設時再定。

## 各股融資成數調整（#1374）

研究 DB 的 `margin_ratio_adjustments`：上市 2011 年起、上櫃 2007-06 起，主管機關對各股調降融資比率、提高融券保證金成數的紀錄（含之後下市的股票），讓用到各股成數的假設（調降成數之後的價格、F3 追繳線改用各股成數）登記得了。來源事實（端點、欄位、三段版面、基準成數、可得時點、授權）在 [DATA_SOURCES「融資成數」](../DATA_SOURCES.md#融資成數)，做法見 [#1369 決定 7505776146](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505776146)。正式 DB 只有 0065 建的空表，不寫入、daily 不抓 `BFIB9U`、scheduler 不動。基準成數不建表，照 DATA_SOURCES 的時間表。

| 欄位 | 內容 |
| --- | --- |
| `exchange`、`symbol`、`name` | `TWSE`／`TPEx`、代號、名稱（上市是最早一份回應的名稱；上櫃沒有名稱，留空） |
| `instrument_id` | 同交易所同代號的 `instruments`；對不到留空 |
| `start_date`、`resume_date` | 見下面兩市的定法 |
| `financing_cut`、`short_margin_raise` | 降低融資比率、提高融券保證金成數（成）；不知道幾成的留空 |
| `reasons_json` | 原因原文（`股價波動過度劇烈`、`成交量過度異常`、`股權過度集中`、`監視第二次處置`、`TDR兌回異常`、`監視業務督導會報決議處置增加調整成數`）：上市一列一個原因；上櫃是備註的全部原因字母 |
| `readable` | 上櫃備註讀不出時 `false`（無資料，見下）；上市一律 `true` |
| `entry_key` | 去重的鍵，見下；唯一鍵是 `source`＋`entry_key` |
| `detail_json` | 上市：`seen`，各季（`2016Q1` 等）的回應（`end`、`raw`、`collected_at`、名稱）與列出它的每個編號 `[編號, 融資, 融券, 恢復日, 累計融資, 累計融券]`；兩個不同的恢復日時加 `resume_conflict`；無日期的編號存原因列與累計。上櫃：第一份、最後一份有它的清單日、它不見的那份清單日、天數，讀不出時加備註原文 |
| `source`、`data_as_of`、`raw_payload_id`、`collected_at` | `twse_bfib9u`：給出恢復日的那份回應（沒有恢復日的是最早一份）的季底或問的那天、raw／`tpex_margin_note`：它不見的那份清單日，還在的是最後一份清單日；第一份清單的 raw |

**命令**：[`worker.margin_ratio`](../../backend/worker/margin_ratio.py)，`margin-ratio backfill [--from YYYYQn] [--to YYYYQn] [--feed twse|tpex] [--reapply] [--max-requests N] [--dry-run]`。`--from` 未指定是 2011Q1（不可更早，2009、2010 年的回應沒有日期與成數），`--to` 未指定是台北今天的季；`--feed` 可重複，未指定兩個都跑。

- **上市**：`BFIB9U` 一季一個請求（`startDate` 季初、`endDate` 季底或今天），2011Q1～2026Q4 約 64 個。回應列出期間內**有效過**的全部調整；編號只是那份回應的序號，**一個編號是一個狀態清單**（某個原因開始或恢復時那檔的全部原因列加「累計：」列）。**一次調整一列**：每個有起日的原因列是一個（代號、原因、起日），`entry_key` 是這三者的雜湊（不含恢復日、成數、編號與名稱），同一次調整在相鄰季、在同一份回應的好幾個編號、或以兩種名稱寫法（`中  和`／`中和`）重複出現，都只有這一列；`reasons_json` 只有那個原因。**成數**取它最早一個編號（開始的那份清單）上那個原因列的融資、融券（空白存 NULL）；編號的「累計：」留在 `detail_json` 供核對。**恢復日**：之後的清單列出恢復日時更新這一列（`updated`），不新增；同一次調整出現兩個不同的恢復日（例如 3167 監視 2026-10-20 起有 10-28、10-29）時，取較晚公布的（較晚的季、同一份回應裡較後的編號），兩個都留在 `detail_json.resume_conflict`，輸出計數（`resume_conflicts`）並列前 50 個（`conflicts`）。民國轉西元，空白存 NULL。一個編號沒有任何日期的（2011 年 13 個）組不出鍵，以代號與全部原因列的內容雜湊存一列，`start_date` 留空、計在 `undated`。
- **上櫃**：**0 個請求**，讀 [`margin_lists`](../DATA_SOURCES.md#融資標的清單)（TPEx）每天的 `members_json` 備註。去掉空白後依清單日讀三段版面：2007-06-01～2011-01-13 `$`＋原因字母（成數留空）；2011-01-14 起一位數（融資降幾成，融券留空）；2014-04-18 起兩位數（融資、融券）。`O`、`@`、`X`、`%`、`*`、`!` 不是調整、不存；字母 `A`～`D` 對到上表的原因。只有旗標的備註不是調整。**讀不出的組合**（2007～2011 只有原因字母沒有 `$`、該段不該有的位數、`E`、第三個數字等）不猜，照樣切成區間、`readable=false`、成數與原因留空，備註原文存在 `detail_json.note`，輸出列出各備註的區間數。同一檔連續幾份清單是同一個調整（成數與原因相同，旗標不算）就是一列；`entry_key` 是代號＋第一份清單日。清單 D 的備註是**次一營業日**的狀況，所以 `start_date` 是第一份有它的清單的下一份清單日，`resume_date` 是第一份沒有它（沒有這檔也算）的清單的下一份清單日；下一份清單還沒存時留空。上櫃每次都整批重建（新增、改值、刪掉不再切出的列）。
- **冪等**：一季一筆 `ingestion_runs`（`run_type=margin_ratio_backfill`，`request_key` `margin_ratio:twse:<YYYYQn>`，`metadata_json` 記 raw、問的那天與計數）。**過了季底才問過的季不再問**，還沒過完的季（與季底前問的季）下次再問；同一天重跑只問當季、寫入 0 列。上市一列的 `detail_json.seen` 以季為單位：重問一季就換掉那一季的紀錄，所以隔天重問當季、或季底後再問那一季（回應問到的日子不同、是新的 raw）時，該季列到的調整會是 `updated`。`--reapply` 改讀各季已存的 raw 重寫（0 個請求）。
- **失敗不猜**：請求失敗（例如 504）、回應不是這個版面（`stat` 不是 OK 也不是查無資料、欄名不是那 8 欄、編號沒有累計列、原因不在已知清單、日期或成數讀不懂、一個編號混了別的代號、有恢復日沒起日），**整季不寫**、記 `failed`、列在 `failed_quarters`，這次執行不再問那一季，下次跑再問；回應的 raw 照樣留著。`sources.fetch_json` 遇 5xx 自己會重試（最多 3 次），所以一個 504 的季最多送 3 個 HTTP 請求。連續 5 季的請求失敗就停（`stopped`）；`--max-requests` 送這麼多個請求後停。
- **請求間隔**：同 host 至少 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，命令自己等。一季一個 commit，中斷後重跑就是續跑。
- **`--dry-run`**：只印要問的季（`twse.planned`、`planned_requests`）與上櫃清單的期間；不送請求、不寫 DB、不持有維護模式。
- **拒絕與維護模式**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就拒絕（`refused`、exit 2），不開 session、不送請求；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75）。`--from` 早於 2011Q1、`--to` 早於 `--from` 或晚於台北今天的季也是 `refused`（JSON、exit 2）；`--feed` 不是 `twse`／`tpex` 時由參數解析先擋，印 usage、exit 2。有失敗或停下的季是 `partial`、exit 2。

**可得時點**：兩市頁面都說公布的是「次一營業日」的狀況，上架時刻沒寫、沒實測。研究用保守的規則（[DATA_SOURCES](../DATA_SOURCES.md#融資成數)）：**`start_date`、`resume_date` 是生效日，前一個營業日收盤後才知道**（上櫃的公布日是 `detail_json.first_list_date`、`ended_list_date`）；T 日收盤前的決定不能用 `start_date` 是 T+1 的列。

**算某一天的成數**：融資成數＝基準成數 − 調降成數。兩市都是區間查詢：那天 `d` 有效的列是 `start_date ≤ d` 且（`resume_date` 大於 `d`，或 `resume_date` 空白**而且還在**）。**`resume_date` 空白不一定是還在**：上櫃在最後一份已存清單就結束的段，`resume_date` 空白、`detail_json.ended_list_date` 有值（恢復日是下一份還沒存的清單日）；上市還沒有任何回應列出恢復日時才是空白。所以「還在」是 `resume_date` 空白且（上櫃）`ended_list_date` 也空白。
  - **上櫃**：一檔一天最多一段，那段的 `financing_cut` 就是調降（備註本身是合計）；基準 2014-10-31 以前 50%、2014-11-03 起 60%。`$` 段與 `readable=false` 的段不知道幾成。
  - **上市**：基準 60%。一檔一天可能有好幾列（好幾個原因），照 [DATA_SOURCES 的調降規則](../DATA_SOURCES.md#融資成數)合成：三個一般原因（股價波動、成交量、股權集中）合計以一成為限，監視第二次處置六成，合計至多六成。其他原因（TDR 兌回異常、監督會報決議）的成數照列上的值加進去，同樣受六成上限。融券保證金照同樣的方式合成。2011～2014-04 的列只有融資的成數。可以拿當天最後一個編號的累計（`detail_json.seen` 的第 5、6 欄）核對。

```sql
-- 上市某檔某天的調降（d 換成日期，例如 '2026-11-25'）
with active as (
  select symbol, json_extract(reasons_json, '$[0]') as reason, financing_cut as cut, short_margin_raise as raise
  from margin_ratio_adjustments
  where source = 'twse_bfib9u' and start_date <= :d
    and (resume_date > :d or resume_date is null)
)
select symbol,
       min(6, coalesce(max(case when reason in ('股價波動過度劇烈', '成交量過度異常', '股權過度集中') then min(cut, 1) end), 0)
              + coalesce(sum(case when reason not in ('股價波動過度劇烈', '成交量過度異常', '股權過度集中') then cut end), 0)) as financing_cut
from active group by symbol;
```

**輸出**：一個 JSON。`status`、`range`、`requests`、`stopped`、`duration_seconds`；`twse` 下 `quarters`、`done_before`、`requested`、`reapplied`、`not_answered`、`success`、`failed`、`failed_quarters`（季與訊息）、`entries`（回應裡的編號數，AC 用的編號數從這裡讀）、`reason_rows`（有起日的原因列數）、`inserted`／`updated`／`unchanged`、`undated`、`resume_conflicts` 與 `conflicts`（前 50 個：代號、原因、起日、各恢復日；算的是表裡全部上市列）、`unmatched` 與 `unmatched_codes`（前 200 個）；`tpex` 下 `lists`（清單期間）、`list_days`、`runs`、`inserted`／`updated`／`unchanged`／`removed`、`open`（還在的）、`no_value`（`$` 段）、`unreadable`、`days_readable`／`days_unreadable`（檔日數）、`unreadable_notes`（各備註的區間數）、`unmatched` 與 `unmatched_codes`。回報以表的 SQL 為準，例如：

```sql
-- 各年、各來源的列數、有起日的列數、檔數（AC-1、AC-2）
select source, strftime('%Y', coalesce(start_date, data_as_of)), count(*), count(start_date), count(distinct symbol)
from margin_ratio_adjustments group by 1, 2;
-- 上市某一年回應裡的編號數：各季的計數在 ingestion_runs（季查詢會重複列跨季還在的調整，所以 2011 年的編號數不是 2011Q1～Q4 的 entries 加總，要比四季去重後的內容數；月查詢的編號數如 2016-01 的 115 季查詢重現不了）
select data_as_of, json_extract(sl_json(metadata_json), '$.entries'), json_extract(sl_json(metadata_json), '$.reason_rows'), json_extract(sl_json(metadata_json), '$.inserted')
from ingestion_runs where run_type = 'margin_ratio_backfill' order by data_as_of;
-- 上櫃某個月有調整註記的檔數（含讀不出的另列）
select readable, count(distinct symbol) from margin_ratio_adjustments
where source = 'tpex_margin_note'
  and json_extract(detail_json, '$.first_list_date') <= '2016-01-31'
  and json_extract(detail_json, '$.last_list_date') >= '2016-01-01'
group by 1;
-- 對不到 instruments 的代號與之後下市的檔數
select exchange, symbol, min(start_date), max(start_date), count(*)
from margin_ratio_adjustments where instrument_id is null group by 1, 2;
select m.exchange, count(distinct m.symbol) from margin_ratio_adjustments m
join instruments i on i.id = m.instrument_id where i.status = 'delisted' group by 1;
-- 上櫃讀不出的備註
select json_extract(detail_json, '$.note'), count(*) from margin_ratio_adjustments
where readable = 0 group by 1 order by 2 desc;
```

**跑法**（研究 volume 同時只有一個寫入者；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1374 的 backend image；R 同「跑一批」。先 docker ps，不在台北 21:15～23:30 起跑
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run --rm "${R[@]}" "$IMG" python -B -m worker.cli margin-ratio backfill --dry-run   # 印要問的季，不送請求
docker run -d --name research-1374-margin-ratio "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli margin-ratio backfill > /data/logs/margin-ratio.json 2> /data/logs/margin-ratio.err; echo $? > /data/logs/margin-ratio.exit'
# 驗冪等：同一行再跑一次，只問當季（1 個請求），上市、上櫃都寫入 0 列
```

**實跑**（2026-12-08，統籌，[讀回 7522447415](https://github.com/YiCheng0608/stock-lab/issues/1374#issuecomment-7522447415)；`mode=ro` 讀，證據在 `stock-lab-data/evidence/1374/readback/`）：上市 64 季 5,626 列、上櫃 10,235 段。

- **image 與 `init-db`**：`init-db`（0064→0066）台北 19:38:52 起跑（[承諾 7515717692](https://github.com/YiCheng0608/stock-lab/issues/1374#issuecomment-7515717692)），21:40 結束，exit 0。image `t1374-backend:9005eb4a` 23:31 從 `9005eb4a` 重建（9 秒）；image 內最後一個 revision 與研究 DB 的 `alembic_version` 都是 `0066`。
- **耗時**：`--dry-run` 0 個請求（上市 64 季 2011Q1～2026Q4，上櫃讀 `margin_lists` 2007-04-23～2026-11-13）；正式 `research-1374-margin-ratio` 23:31:48～23:35:55，exit 0，242 秒，64 個請求，64 季 `success`、`failed` 0。冪等重跑 16.5 秒，只重問 2026Q4（1 個請求）：上市 inserted／updated 0（unchanged 214），上櫃 inserted／updated／removed 0（unchanged 10,235）。
- **覆蓋與列數**：

  | | 上市 `twse_bfib9u` | 上櫃 `tpex_margin_note` |
  | --- | --- | --- |
  | 列數（有起日） | 5,626（5,611；沒有日期的編號 15 列：2011 年 13、2015 年 2） | 10,235 段（10,230） |
  | 檔數 | 838 | 815 |
  | 覆蓋 | 64 季的 run 全部 `success`，`data_as_of` 2011-03-31～2026-12-08 | 清單 4,807 份，2007-06-04～2026-11-13 |
  | `source`／`data_as_of`／`raw_payload_id` 空值 | 0／0／0 | 0／0／0 |
  | `instrument_id` 空值 | 202 列、12 個代號 | 0 |
  | 讀不出（`readable=0`） | 0 | 624 |
  | 恢復日空白 | 122 | 182（其中 168 段到最後一份清單都還在） |

  - 跨季重複只存一列：`entry_key` 同一來源沒有重複；列在兩季以上的 2,261 次調整（共 5,889 次季別出現）都只有一列。
  - 起日早於 2011 的上市列 10 列（2002、2008 各 1，2010 年 8 列）：這些調整 2011Q1 時還在，照回應寫入。
  - 上市恢復日空白的 122 列裡（有日期的 107 列），41 列最後出現在 2026Q4 以前，回應始終沒有給恢復日。
  - 上櫃讀不出的 624 段：`C` 266、`A` 146、`OX A` 96、`OX   C` 45、`X   C` 29、`@  A` 18、`X A` 10、`52   A    51` 3，其餘 11 段每種 1～2 段。只有 `$`、沒有原因字母的段存成讀得出、原因空白，共 468 段。
  - 上櫃成數依版面（分段看 `start_date`，交界日前後會差一天）：2011-01-14 以前的 1,068 段讀得出、成數全是 NULL；2011-01-14～2014-04-17 的 695 段融券都是 NULL，融資成數只空 2 段；2014-04-18 起的 7,848 段融資成數都有值，融券空 2 段。
- **對不到 `instruments` 的代號**（全部上市，都是 DR 或海外第一上市，研究 DB 的 `instruments` 沒有）：910482 聖馬丁、910579 歐聖、9106 新焦點、910801 金衛、910948 Z-OBEE、911611 中泰山、911612 滬安、911616 杜康-DR、912398 友佳-DR、913889 大成糖、9157 陽光能、9188 精熙-DR。
- **`resume_conflicts`**：16 次，取最後一則（例如 3167 2026-10-20 起，10-28／10-29 取 10-29；911612 2015-10-27 起有 4 個恢復日）。
- **對 #1369（AC-2）**：用工具的 parser 讀 #1369 存的回應，逐筆對研究 DB。2011 整年、2016 整年、2016-01、2023-01 四份回應的（代號、原因、起日）197、369、91、117 種全在表裡，恢復日不同 0；檔數與下市數和 #1369 相同（2011 年 100 檔、下市 15、TDR 4；2016 年 211 檔、下市 15；2023-01 109 檔、下市 3；2016-01 編號相同）。季查詢的編號加總和整年不同（2011 年四季 413、2016 年 817），因為跨季還在的調整每季的回應都會列；去掉編號比內容，2011 年四季 366 種、2016 年四季 667 種，都和整年回應完全相同（雙向差集 0）。上櫃有調整註記的檔數 2010-01 34、2016-01 147、2023-01 172，和 #1369 相同（2010-01 另有 12 檔只有讀不出的段）。
- **對 raw（AC-3）**：程式依規則抽樣（固定 seed），兩市各 10 列逐列核對（上市對 `BFIB9U` 原回應那個編號的原因列與累計列；上櫃對已存 raw 的備註原文，看起訖前後各一份清單），不符 0 列。
  - 上市 2011～2014 的成數 NULL：原因列的融資、融券兩格空白，只有累計列寫 1（2011 年 64、2012 年 170、2013 年 185、2014 年 56 列），累計值留在 `detail_json.seen`。「原因列空白」不是「沒有調整」。
  - 上櫃一段是一種備註狀態：例如 6683 的股價波動調整（`11   A`）遇到監視處置變成 `62   A  D`，存成前、中、後三段。研究工具要算「一次調整」時，要自己把相鄰的段接起來。

開發時的試讀（2026-12-08，PR 合併前，寫暫存 DB，不是上面的實跑）：

- **上市**：#1369 存的整年回應（evidence，0 個請求）讀得懂：2011 年 366 個編號（有日期 353）、2016 年 675 個、2016-01 115 個、2023-01 133 個。實際送 4 個請求（2011Q1、2016Q1、2016Q2、2026Q4，同 host 間隔 3.6 秒，寫暫存 DB），之後以 `--reapply` 重讀（0 個請求）：858 個編號、947 個有起日的原因列，存成 **502 列**（489 次調整＋13 個無日期的編號）；各季的調整數 2011Q1 64（含無日期 13）、2016Q1 147、2016Q2 135（其中 56 次是 Q1 已有、`updated` 補恢復日或加列出它的編號）、2026Q4 212；第二次重讀寫入 0 列；恢復日衝突 1 個（3167 監視 2026-10-20 起，10-28／10-29，取 10-29）。4526 東台 2026Q4 切成兩列：股價波動 2026-11-12～11-30（1／1）、監視第二次處置 2026-11-24～12-01（6／1）。
- **上櫃**：研究 DB `margin_lists`（`mode=ro`）2007-04-23～2026-11-13 共 4,807 份清單，切出 10,235 段，其中讀不出的 624 段（2007～2011 只有字母沒有 `$` 的 `C` 266、`A` 146、`OX A` 96 等，`52   A    51` 這類第三個數字 7 段，`E` 2 段），還在的 168 段；有調整註記（讀得出）的檔數 2010-01 34、2016-01 147、2023-01 172，和 [#1369 回報](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)相同。

**限制**（照來源存，不改值）：

- **上市 2010 年以前沒有**：`BFIB9U` 2009、2010 年的列只有代號與原因，日期與成數全空白（[DATA_SOURCES](../DATA_SOURCES.md#融資成數)）。
- **上櫃 2007-06-01～2011-01-13 不知道幾成**：`$` 段的 `financing_cut`、`short_margin_raise` 都是 NULL，不補值；2011-01-14～2014-04-17 只有融資的成數。
- **上市的成數是開始那份清單上的值**：同一次調整之後若改了成數（規則上不會），表裡看不出，要看 `detail_json.seen`。季查詢之前就開始的調整，最早看到的清單可能已經是恢復的那份，成數會是 NULL。
- **上櫃的段以清單為準**：沒存到的清單日會讓前後兩段接成一段；某檔某天不在清單裡（停止信用交易、下市）也算結束。
- **上櫃的兩種人為切段**：版面交界日（2011-01-14、2014-04-18）前後的備註讀法不同（`$` 段成數 NULL、一位數段沒有融券），還在的調整會在交界切成兩段，前一段的 `resume_date` 不是真的恢復；2007-06-01 第一份清單就有的段是左截斷，`start_date` 一律是下一份清單日（2007-06-04），實際起日更早。
- 研究工具讀這張表的是 `round43_research`（#1413，BD1 的 r(d)，讀法見 [evidence.md「第四十三輪 BD1 的假設」](../spec/evidence.md#第-2-步的工具)）。

## 注意股票與處置股票（#1090）

上市櫃每一則注意股票公告與每一段處置期間，含之後下市、轉板的公司，寫進 `trading_attentions` 與 `trading_disposals`。來源、欄位與可得時點見 [DATA_SOURCES](../DATA_SOURCES.md#注意股票與處置股票)。正式 DB 只有空表，daily 不收（#1086 [決定 7208544050](https://github.com/YiCheng0608/stock-lab/issues/1086#issuecomment-7208544050) D2）。

**跑法**：照[跑一批](#跑一批)的 `docker run -d … "${R[@]}" "$IMG" sh -c 'python -B -m worker.cli trading-notices backfill > /data/logs/trading-notices.json 2>&1'`。不給月份時，從各 feed 最早可得的月份補到最新的完整月份（台北）：上市注意與處置 2001-01、上櫃注意 2002-02、上櫃處置 2003-09 起。之後再跑同一行，只補新的完整月份。

- **請求**：每個 feed 每月 1 個，全歷史約 1,200 個。同一個 host 間隔 3.5 秒；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，程式自己等。上市兩個 feed 和其他上市回補用同一個 host，不同時跑。
- **接續**：每個 feed 每月一列 `ingestion_runs`（`run_type=trading_notices_month`，request key `trading_notices_backfill:<feed>:<YYYY-MM>`）。已成功的月份不再請求，失敗的下次重問；`--max-requests N` 送 N 個請求後停，下次接著跑。`--reapply` 時已成功的月份不請求，改讀已存的 raw 重寫，沒有差異時 `changed` 是 0；還沒成功的月份照樣請求。月份參數不合理時（起月晚於迄月、迄月不是完整月份、未知的 feed）拒絕，不送請求，exit 2。
- **只在研究 DB**：沒有 `research-db.json` 時拒絕（exit 2）。起跑時持有維護模式。
- **處置跨月**：處置的查詢篩的是期間重疊，所以每月的查詢一律查到下個月月底，每列只由公布日所在月份的那個請求寫入。月底公布、下個月生效的處置也查得到，跨月重複的列只寫一次。以「交易所＋代號＋公布日＋處置起日」為鍵。
- **哪些列**：回應的每一列都存，權證、ETF 也存。研究 DB 有同交易所、同代號的普通股、`ipo` 或 ETF 標的時填 `instrument_id`，沒有就留 NULL、`symbol` 照存（D3）。代號重用的公司（[日線排除清單](#研究工具的日線排除清單)）照現有標的寫入，研究工具照排除清單處理。
- **空日**：上櫃沒有公告的日子會印一列佔位列（「本日無公布注意交易資訊」「本日無處置資料」）。這一列不寫進表，只把日期記在那個月 manifest 的 `metadata_json.empty_days`。同一天另有資料列時（上櫃注意 2004-06-07 就是），那天不算已核實沒有，改記在 `placeholder_with_rows`，資料列照寫。上市沒有佔位列，沒有列就是沒有。
- **讀不到就留空**：
  - 上市的「累計」隨查詢期間變，不存，`cumulative_count` 一律 NULL。上櫃的照存。
  - 款次只讀括號裡的「第X款」；上櫃 2008 年以前的注意沒有款次，留 NULL。
  - 撮合間隔與預收只從處置內容讀。預收認「收取全部」「收取…價金／款券」「收足…款券／價金」（如上櫃 2008 年「應先收足款券始得辦理買賣」、2009～2012 年「應預先收足買進之價金或賣出之證券」）與「預收」；「收足融資自備款或融券保證金」是信用交易的保證金，不算。上市 2013 年以前的處置內容空白，三欄都是 NULL。「收足五成款券」這類處置措施照原文存在 `measure`，不拿來推預收。處置內容寫了兩種間隔時，間隔留 NULL。寫到預收或撮合間隔的句子（以「。」「；」與換行切句）都是「取消」時（只取消原本處置的上櫃公告），兩欄都留 NULL；取消句之外另有新處置句時，預收照新處置句讀，撮合間隔照上一句的規則（取消句與新處置句寫了不同間隔就留 NULL）。取消與新處置寫在同一句時，整句算取消、兩欄都留 NULL。上市的「如遭取消或採行變更交易方法」不算取消；其他取消說法（「如經取消」「若遭取消」、新處置句裡的「取消信用交易」）沒有涵蓋，會被當成取消（[#1167](https://github.com/YiCheng0608/stock-lab/issues/1167)）。
  - 認不得的版面、讀不懂的格子、回應的查詢期間不對、注意列或上櫃處置佔位列的日期在查詢期間外，那個月整月失敗，不寫任何列。處置資料列的公布日在查詢期間外不算錯（期間重疊查得到上個月公布的），只計入 `other_month`、留給它的月份寫。
- **限制**：處置迄日是交易所最後的版本，可能是公布後才調整的（「開休市日變動則調整處置迄日」）。

## 季報的實際上傳時間（#1100）

`financial_report_filings` 是 TWSE 電子書 `t57sb01` 每個季報檔的上傳時間（來源、限流與口徑見 [DATA_SOURCES](../DATA_SOURCES.md#季報的實際上傳時間)），實作在 [`worker/report_filings.py`](../../backend/worker/report_filings.py)。分四步，只有第 3 步寫 DB：

1. **`filings plan --dir /out`**：從研究 DB 列出 2013 年起有季報（`fundamental_snapshots`）的「代號 × 年」，寫 `targets.json`。只讀 DB；同一代號在兩個交易所（轉板）只算一個請求。
2. **`filings fetch --dir /out [--max-requests N]`**：照 `targets.json` 一個請求抓一頁，不碰 DB、不需要 `research-db.json`，可以和其他任務的研究 DB 寫入並行。
   - 頁存在 `raw/<代號>/<民國年>.json`（請求的 form、狀態碼、抓取時間與回應原始位元組的 base64），`manifest.json` 記每頁的 sha256，`requests.jsonl` 記每個請求。已存、sha256 相符、而且照現在的判定仍算是頁的，不重抓，重跑就是續跑。舊判定存下、現在判成失敗的頁（例如被截斷的），`write` 當成還沒抓（`not_fetched`）；下次 `fetch` 先把舊檔移到 `failed/<代號>/<民國年>.<時間>.stale.json`，再重問。
   - 請求之間至少 6 秒；台北 20:30～23:30、08:00～09:00、偶數整點前 10 分到後 10 分不發，遇到就等到時段結束（程序不退出）。
   - 「查詢過量」、HTTP 403／429、其他非 200、空回應、不是公司表也不是「查無所需資料」的頁（例如金控的子公司選單）、表後面沒有 `</table>`（回應被截斷）、沒有回應，都是失敗，不存成頁；本文留在 `failed/<代號>/`。連續 3 次失敗就停（`failed`、exit 1），`stopped` 寫最後一個成功的頁；不自己加長間隔續跑，先回報。沒抓完是 `partial`、exit 3。
   - 目錄放主機的 `stock-lab-data/evidence/1100/`（bind mount 到 `/out`），結案後還在：裡面放了 `.keep`，[主機清理](LOCAL.md#主機清理)不會把它打包（#1440）。其他 `evidence/<n>/` 在 Issue 關閉 30 天後會打包成 `<n>.tar.zst`，要用時照主機清理的一行命令解開；`-v` 掛到已打包的目錄，Docker 會建一個空目錄，`plan`／`fetch` 會從零重抓。
3. **`filings write --dir /out [--dry-run] [--accept-names FILE]`**：只在研究 DB 跑（沒有 `research-db.json` 就 `refused`、exit 2，`--dry-run` 也查），持有維護模式，不發請求。照當下研究 DB 重算目標，讀已存的頁寫入，一筆 `run_type=financial_report_filings_backfill` 的 run；重跑冪等（`unchanged`），更(補)正欄變了的列 `updated`。輸出的 `lists`：
   - `not_fetched`（還沒抓的，前 50 個）、`no_data`（查無所需資料）、`page_failed`（讀不懂的頁，整頁不寫）。
   - `name_mismatch`：頁首名稱和標的名稱對不上的（規則見 DATA_SOURCES），不寫。人工核過的放進 `--accept-names` 的 JSON 陣列，每項要有 `symbol`、`page_name`、`db_name`、`reason`。最新一份是 `stock-lab-data/evidence/1175/accept-names.json`（#1100 的 10 筆加 #1175 的 2867；`evidence/1175/` 放了 `.keep`，不會被打包，#1440），重跑用最新那份；之後再加的放各自任務的 evidence 目錄、在那個目錄放 `.keep`，並把這裡改指過去。
   - `old_layout`：只剩舊種類報表的季，不寫。
   - `unassigned`：轉板代號同一年有兩個標的、這一季兩個都沒有季報時，不猜歸屬，不寫。兩個都有時兩個都寫，同一批列在兩個 `instrument_id` 下各一份（[#1175 決定](https://github.com/YiCheng0608/stock-lab/issues/1175#issuecomment-7362964141)，口徑見 [DATA_SOURCES](../DATA_SOURCES.md#季報的實際上傳時間)）。歸屬看該代號全部的標的；名稱對不上的那個標的的季不寫，也不會轉給另一個標的。
   - **舊列不會自己刪**：`write` 只新增或更新。歸屬規則或研究 DB 的季報改了之後重跑，原本寫在另一個標的下的列會留著。這時先刪同一代號、同一年在 `financial_report_filings` 裡不該屬於該標的的列（`DELETE … WHERE instrument_id = ? AND period_end BETWEEN ? AND ?`，刪前把列數貼到 Issue），再跑 `write`；`raw_payloads` 不動。
4. **`filings coverage`**：依年份 × 標的狀態列有季報的家數與季數、有實際申報日（`report_filings.filing_date`）的家數與季數、覆蓋率與沒查到的標的 id。只讀。

```bash
# 換值：IMG＝含 #1175 的 backend image；O＝主機上的 evidence/1100 目錄（存頁的目錄）；A＝最新的 accept-names.json 所在目錄（現在是 evidence/1175）
docker run --rm -v stock-lab-research:/data -e STOCK_DATA_DIR=/data -v "$O:/out" "$IMG" \
  python -B -m worker.cli filings plan --dir /out
docker run -d --name t1100-fetch -v "$O:/out" "$IMG" \
  sh -c 'python -B -m worker.cli filings fetch --dir /out > /out/fetch.json 2> /out/fetch.err'
docker run -d --name research-<issue>-write -v stock-lab-research:/data -e STOCK_DATA_DIR=/data -v "$O:/out:ro" -v "$A:/acc:ro" "$IMG" \
  sh -c 'python -B -m worker.cli filings write --dir /out --accept-names /acc/accept-names.json > /data/logs/filings-write.json 2>&1'
```

- `plan`、`coverage` 只讀 DB，但研究 volume 不掛唯讀：沒有其他容器開著 DB 時沒有 `-shm`，唯讀掛載開不了（`unable to open database file`，2026-11-30 實測）。`write --dry-run` 也一樣；那次另有容器開著研究 DB，唯讀掛載才跑得動。
- **耗時**（2026-11-27～11-30 實測，[#1100 回報](https://github.com/YiCheng0608/stock-lab/issues/1100#issuecomment-7271418471)）：
  - `fetch`：26,386 個目標加重問 57 個，共 26,443 個請求，間隔中位數 6.0 秒。11-27 18:10 起跑，11-30 12:18 跑完，跨 66 小時；扣掉不發的時段實際發送 44 小時。失敗只有零星的 HTTP 502 與沒有回應（57 個，沒有連續 3 次），第一次結果是 `partial`，再跑一次 `fetch` 只重問這些頁，6 分鐘補齊。
  - `write`：0 個請求，26,406 個目標、151,111 列 38 分鐘；`--dry-run` 不寫，1 分 46 秒。
  - `coverage` 11 秒。
- **補寫的實測**（[#1175](https://github.com/YiCheng0608/stock-lab/issues/1175)，2026-12-03，image `v1.2.93`，[AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/1175#issuecomment-7373488791)）：
  - 先把 `targets.json` 備份到 `evidence/1175/`，重跑 `plan`；沒存頁的正好是上次 `write` 的 20 個 `not_fetched`。
  - `fetch` 送出 21 個請求、2 分 15 秒：1 個 HTTP 502，再跑一次只重問那頁。已存的 26,386 頁照 sha256 與現行判定沿用，不重抓。
  - 順序：`--dry-run` 用 #1100 的 `accept-names.json`（10 筆），列出 2867/114、115 的 `name_mismatch` 2 筆 → 人工核過，加進 `evidence/1175/accept-names.json`（11 筆）→ `write` 用它，11 分鐘：`inserted` 2,246、`unchanged` 151,111、`name_mismatch` 0。
  - `rows` 是「標的 × 列」的寫入次數，實際寫入時等於 `inserted`＋`updated`＋`unchanged`（`--dry-run` 的 `rows` 照算，其餘三項都是 0）；轉板前的季兩邊都寫，這些列算兩次。`unassigned_rows`、`old_kind_rows` 仍按頁上的列各算一次。
  - 讀回（唯讀；計數、轉板列、1472、`PRAGMA integrity_check`、`foreign_key_check`）16:25～17:17，約 52 分鐘，幾乎都花在 `integrity_check`。
- **記憶體**：`fetch` 只放一頁在記憶體；`write` 逐頁讀、每 200 個目標 commit 一次，實測峰值 150 MiB（`docker stats` 每 20 秒取樣）。

## 外資持股（#1121）

研究 DB 每天的外資持股（`foreign_holdings_daily`）：發行股數（這張表的分母）、外資持有股數、持股比率、尚可投資股數、法令投資上限、陸資上限、上市的異動原因與最近申報日期、上櫃的備註。端點、欄位、兩版與可得時點見 [DATA_SOURCES](../DATA_SOURCES.md#外資持股)，做法見 [#1117 決定](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230109916)。正式 DB 只有 0047 建的空表，不寫入。

**兩個 feed**（同一個 `valuation backfill`，[`worker.valuation_backfill`](../../backend/worker/valuation_backfill.py)；交易日、標的、逐日 manifest、`--reapply`、整天失敗、請求規則與維護模式都照[上一節](#股價淨值比與發行股數1075)）：

| feed | 來源 | `source` | 第一天 | 請求 |
| --- | --- | --- | --- | --- |
| `twse-foreign` | `twse-shares` 已存的 `MI_QFIIS` raw：當天 `valuation_backfill:twse-shares:<日>` manifest 的 `raw_payload_id`，列也指向同一份 raw | `twse_mi_qfiis` | 2004-02-11 | 0 |
| `tpex-foreign` | TPEx `POST www/zh-tw/insti/qfii` | `tpex_insti_qfii` | 2007-05-10（之前回空表；上櫃日線 2007-04-23～05-09 的 12 天計 `not_published`） | 每個交易日 1 個 |

- **`twse-foreign` 跟著 `twse-shares`**：同一個程序裡每個交易日先跑 `twse-shares` 再跑它（`--feed` 的順序不影響）。`twse-shares` 那天還沒有 raw 時計 `not_answered`、不寫 manifest，下次再讀；`twse-shares` 存的回應讀不懂時，這天也記失敗。
- **整天失敗**：上市只認「外資」「外資及陸資」兩版；上櫃只認一種欄名，另比回應的 `date` 與表內民國日期，`totalCount` 要有、要等於列數，空表也失敗。股數不是整數、比率讀不成數字（上櫃要帶 `%`）、申報日期不是民國日期、異動原因去掉 HTML 後不是數字代碼，都整天失敗。
- **值的寫法**：持有 0 股、尚可投資 0 股、比率 `0%` 都存 0，不當缺值；發行股數 0 或空白、空白的比率與備註存 NULL。異動原因拿掉 MOPS 連結的 HTML 標籤（只刪標籤、不補空白：`<a…>2</a>3` 是 `23`、`<a…>2</a> 4` 是 `2 4`，和官方沒有連結時的寫法 `45` 一致），連續空白併成一個，空白存 NULL；最近申報日期民國轉西元，數字 `0` 存 NULL。上市 2004-02-11～07-23 的上限 `0.00` 存 NULL（[#1117 決定](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230109916)第 4 點；那段的異動原因 `1` 照存）；之後的 `0.00` 照存。上市舊版沒有陸資上限、上櫃沒有陸資上限與異動原因、上市沒有備註，都是 NULL。

**跑法**（`IMG`、`R` 同上一節；上市 0 個請求，上櫃 4,796 個，估約 5 小時加台北 21:15～23:30 的等待；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
df -h /    # 至少 5 GiB 可用才跑（#1117 決定第 5 點）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1121-foreign "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli valuation backfill --start 2004-02-11 --end <日線截止日> --feed twse-foreign --feed tpex-foreign > /data/logs/foreign.json 2> /data/logs/foreign.err; echo $? > /data/logs/foreign.exit'
```

兩個 feed 不同 host，一個程序依日期交錯；上市那邊不送請求，每天只讀一份 raw（輸出計 `reapplied`）。

**實測**（2026-11-30～12-01，研究 DB 日線截止 2026-11-13，[#1121](https://github.com/YiCheng0608/stock-lab/issues/1121)）：

- **init-db**：不用另跑；研究 DB 已由前面的回補升到 `0052_index_constituent_changes`，`foreign_holdings_daily` 已在。
- **回補**：18:31～01:29（6 小時 58 分，含 21:15～23:30 的等待；`duration_seconds` 25,096），exit 0。請求 4,796 個，全是 `insti/qfii`（上市 0 個）。沒有失敗日、沒有重試，`not_answered` 0。上櫃每天約 3.5 秒，就是同 host 的間隔；上市每天不到 0.2 秒。
  - `twse-foreign`：5,602 天 `success`，`unmatched` 238,235（特別股、ETF 等研究 DB 當天沒有日線的代號），`no_row` 6（2005～2006 年 6 檔各 1 天）。
  - `tpex-foreign`：4,796 天 `success`，2007-04-23～05-09 的 12 天 `not_published`。`unmatched` 90,521，`no_row` 186,722：ETF 186,689，其餘 33 是 2640 大車隊上櫃後的 2012-11-07～12-21。
- **列數與大小**：`foreign_holdings_daily` 8,457,332 列（`twse_mi_qfiis` 5,160,970、1,556 檔；`tpex_insti_qfii` 3,296,362、1,118 檔）。持有 0 股的列：上市 54,941、上櫃 99,028。NULL：上市上限 78,678 列，全部在 2004-02-11～07-23；上櫃發行股數 1 列（6594，2018-10-23）。上櫃備註只有 `已達上限`（529 列）。研究 DB 23,338,110,976 → 24,985,227,264 bytes（約多 1.6 GB）；raw 15,890,984 → 16,217,412 KiB（約多 0.3 GB）。
- **覆蓋**（每年 7 月第一個交易日，研究 DB 當天有日線的普通股，條件同[上一節](#股價淨值比與發行股數1075)；之後下市＝現在 `status=delisted`）：每格是有外資持股列的比例、括號裡是有日線的檔數、斜線後是持有 0 股的檔數。每一格的持股比率都不是 NULL。

  | 日 | 上市 | 上市之後下市 | 上櫃 | 上櫃之後下市 |
  | --- | --- | --- | --- | --- |
  | 2004-07-01 | 100.0%（562）／26 | 100.0%（105）／2 | — | — |
  | 2005-07-01 | 100.0%（591）／1 | 100.0%（100）／1 | — | — |
  | 2006-07-03 | 100.0%（596）／2 | 100.0%（84）／1 | — | — |
  | 2007-07-02 | 100.0%（602）／1 | 100.0%（71）／1 | 100.0%（449）／46 | 100.0%（79）／9 |
  | 2008-07-01 | 100.0%（632）／2 | 100.0%（67）／0 | 100.0%（460）／45 | 100.0%（70）／7 |
  | 2009-07-01 | 100.0%（653）／2 | 100.0%（70）／0 | 100.0%（467）／44 | 100.0%（60）／2 |
  | 2010-07-01 | 100.0%（670）／4 | 100.0%（66）／1 | 100.0%（482）／29 | 100.0%（61）／2 |
  | 2011-07-01 | 100.0%（699）／3 | 100.0%（62）／1 | 100.0%（506）／58 | 100.0%（68）／7 |
  | 2012-07-02 | 100.0%（725）／1 | 100.0%（66）／0 | 100.0%（525）／17 | 100.0%（68）／2 |
  | 2013-07-01 | 100.0%（746）／1 | 100.0%（64）／0 | 100.0%（556）／19 | 100.0%（61）／2 |
  | 2014-07-01 | 100.0%（780）／1 | 100.0%（64）／0 | 100.0%（588）／12 | 100.0%（68）／2 |
  | 2015-07-01 | 100.0%（793）／1 | 100.0%（62）／0 | 100.0%（610）／19 | 100.0%（65）／3 |
  | 2016-07-01 | 100.0%（820）／1 | 100.0%（54）／0 | 100.0%（634）／9 | 100.0%（63）／1 |
  | 2017-07-03 | 100.0%（844）／1 | 100.0%（50）／0 | 100.0%（662）／9 | 100.0%（61）／0 |
  | 2018-07-02 | 100.0%（863）／1 | 100.0%（44）／0 | 100.0%（675）／22 | 100.0%（50）／3 |
  | 2019-07-01 | 100.0%（889）／0 | 100.0%（35）／0 | 100.0%（711）／14 | 100.0%（44）／0 |
  | 2020-07-01 | 100.0%（909）／1 | 100.0%（31）／0 | 100.0%（730）／4 | 100.0%（32）／1 |
  | 2021-07-01 | 100.0%（924）／1 | 100.0%（23）／0 | 100.0%（748）／7 | 100.0%（30）／0 |
  | 2022-07-01 | 100.0%（949）／1 | 100.0%（15）／0 | 100.0%（763）／4 | 100.0%（24）／0 |
  | 2023-07-03 | 100.0%（966）／1 | 100.0%（10）／0 | 100.0%（785）／6 | 100.0%（19）／0 |
  | 2024-07-01 | 100.0%（1006）／2 | 100.0%（7）／0 | 100.0%（805）／0 | 100.0%（12）／0 |
  | 2025-07-01 | 100.0%（1039）／1 | 100.0%（6）／0 | 100.0%（820）／2 | 100.0%（7）／0 |
  | 2026-07-01 | 100.0%（1075）／1 | 100.0%（1）／0 | 100.0%（874）／1 | 100.0%（3）／0 |

  上櫃從 2007-05-10 起，所以 2007-07-02 已經有資料；2004～2006 年沒有上櫃日線。
- **逐列核對**：抽 3 天，從 `raw_payloads` 讀當天的回應，用另寫的解析（不呼叫 `parse_twse_foreign`、`parse_tpex_foreign`）逐列比對代號、9 個值欄與 NULL，都是 0 差異：
  - 上市 2009-04-30（「外資」舊版）：官方 744 列，寫入 734 列（6,606 格），另外 10 個代號當天沒有日線。
  - 上市 2009-05-04（「外資及陸資」新版）：744 列，寫入 735 列（6,615 格），9 個沒有日線。
  - 上櫃 2018-07-02：758 列，寫入 725 列（6,525 格），持有 0 股 25 檔；33 個沒有日線。
  - 每列的 `raw_payload_id` 都指向當天那份 raw。再拿另外抓的回應整表比對：上櫃用 #1117 存的同日回應（`evidence/1117/raw/`），上市 2009-04-30 在 2026-12-01 重抓一次（2009-05-04 那時 TWSE 網站維護中，沒抓到）。SHA-256 都和 raw 不同（抓取時間不同），但兩份解析後逐格相同（上櫃 6,822 格、上市 6,696 格）。
- **整庫檢查**：補完、沒有寫入者時唯讀（`mode=ro&immutable=1`）跑，`PRAGMA integrity_check` 是 `ok`（2,512 秒），`PRAGMA foreign_key_check` 沒有列（553 秒）。

**已知限制**（細節見 [DATA_SOURCES](../DATA_SOURCES.md#外資持股)）：

- **上市 2004-02-11～07-23 沒有上限**：要用上限或尚可投資比率的研究從 2004-07-26 起。
- **上櫃 2007-05-10 起**：之前的上櫃日線沒有外資持股。
- **兩市口徑不同**：上市持有股數含集中市場以外的異動，上櫃是「市場買賣之持有股數」；兩個 `source` 分開用，不混。
- **分母只給這張表**：`shares_issued` 不取代 `shares_outstanding_daily`；上櫃的 A 和 `dailyQuotes` 的發行股數有 2～5% 的檔不同。
- **可得時點**：上市公布時刻未公開；上櫃 18:00 與 22:00 更新。研究工具只在 T 晚上 22:00 以後（或 T+1 開盤前）用 T 那一列、T+1 執行。
- **`--end` 不要是當天**：T 日 18:00～21:15 請求 T 日，`tpex-foreign` 會拿到 18:00 版並記 `success`，之後不再問。

## 上櫃三大法人早年（#1755）

研究 DB 的 `finmind_institutional_daily`：上櫃普通股 2007-04-23～2014-11-28 的外資、投信、自營商淨買賣超（股），來源 FinMind，接在官方起點 2014-12-01 之前。口徑、核對結果與使用條件見 [DATA_SOURCES](../DATA_SOURCES.md#上櫃三大法人早年finmind)。正式 DB 只有 `0086` 建的空表，不寫入。

- **和官方分開**：官方值在 `chip_snapshots`，這張表不併進去，`evidence_lib._load_chips` 讀不到它。要用的研究自己讀這張表（目前只有 [`early_history`](../spec/backtest_data.md#早年段)，#1950），並在登記時寫明 2014-12-01 前後換了來源、投信與自營商未經官方核對。
- **一列**是一檔一個交易日：`foreign_net_shares`、`trust_net_shares`、`dealer_net_shares`（某一類沒有列就是 NULL）、`available_date`、`source`（`finmind`）、`raw_payload_id`、`collected_at`（抓取時間，不是當年的公布時間）。
- **沒有列不是 0**：FinMind 那天沒有列就沒有列。官方表的「沒列＝當天沒有法人進出」不能套用在這裡。
- **不寫的列**：那天沒有上櫃日線（例如轉上市之後）、單邊買進或賣出超過當天成交量（列在輸出的 `over_volume`）、2014-12-01 以後。

**三步**（[CLI](CLI.md#現有-worker-cli)）：

1. `finmind-insti plan --dir DIR`：讀研究 DB，把這段有日線的上櫃普通股寫進 `DIR/targets.json`（2026-12-23 是 789 檔）。研究的母體是 `stock` 加 `ipo`，這裡只收 `stock`；`ipo_with_bars` 是這段有日線的 `ipo` 檔數，2026-12-23 是 0，不是 0 就要把條件改成兩種都收。
2. `finmind-insti fetch --dir DIR`：一檔一個請求，存成 `DIR/raw/<代號>.json`，請求記在 `DIR/requests.jsonl`。**不開 DB**，所以研究 volume 有別人在寫時也能跑，`DIR` 用主機目錄。間隔 14.5 秒（每小時約 248 個，匿名上限 300）；台北 07:00～08:50、21:15～23:30 與偶數整點前後 10 分鐘會自己等。不重試；401／402／403／429 立刻停，其他失敗連續 3 個就停。重跑只問缺的。
3. `finmind-insti apply --dir DIR --dry-run` 看每年檔數、列數與缺口，再拿掉 `--dry-run` 寫入：0 個請求，raw 這時才存進研究 raw。一檔一個 commit，中斷可重跑，全部寫過就寫 0 列。

```bash
D=<存回應的主機目錄>
docker run -d --name research-1755-fetch --memory 2g -v "$D:/fm" "$IMG" \
  sh -c 'python -B -m worker.cli finmind-insti fetch --dir /fm > /fm/fetch.json 2> /fm/fetch.err; echo $? > /fm/fetch.exit'
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run --rm --network none "${R[@]}" -v "$D:/fm" "$IMG" python -B -m worker.cli finmind-insti apply --dir /fm --dry-run
docker run --rm --network none "${R[@]}" -v "$D:/fm" "$IMG" python -B -m worker.cli finmind-insti apply --dir /fm   # 寫入；再跑一次要是 changed 0
```

**輸出怎麼讀**：`years` 每年的 `stocks`（有寫入或已存在的列的檔數）、`bar_days`（有日線的檔日）、`rows`、`no_row_days`（有日線、FinMind 沒有列）；`empty_answers` 是整段沒有列的代號；`sessions_without_any_row` 是沒有任何一檔有列的交易日。

## 富櫃50 每日成分股（#1134）

研究 DB 每個上櫃交易日的富櫃50 完整成分股名單（`index_constituents_daily`，`index_code=TPEX50`），給「成分股納入、剔除前後」這類假設在上櫃這一側登記。端點、欄位與授權見 [DATA_SOURCES](../DATA_SOURCES.md#富櫃50-成分股)，來源歸類見 #1 [決定 7233265682](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7233265682)，回補做法見 [#1130 決定 7233275054](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233275054)。正式 DB 只有 0049 建的空表，不寫入。

**feed `tpex50-daily`**（同一個 [`valuation backfill`](#股價淨值比與發行股數1075) 命令，`--feed tpex50-daily`）：`POST https://www.tpex.org.tw/www/zh-tw/indexInfo/r50`，form `type=cnst&date=YYYY/MM/DD&response=json`，每個交易日 1 個請求，`source=tpex_indexinfo_r50`。交易日、逐日 manifest、`--reapply`、請求間隔、21:15～23:30 等待、`research-db.json` 與維護模式都和 [#1075 那一節](#股價淨值比與發行股數1075)的四個 feed 一樣。

- **第一天 2010-04-30**：頁面「本資訊自民國99年4月30日起開始提供」，2010-04-29 回 `stat ok`、`totalCount 0`、空表；早於這天的上櫃交易日不請求（`not_published`）。
- **一列一個代號**：表是 4 組（`序號`、`股票代號名稱`）並排，一格是 `代號&nbsp;名稱`（`1565&nbsp;精華`），拆成 `symbol` 與 `name_in_source`（名稱原文，含 `-KY`）；最後一列不足 4 組時以 `""` 補齊。官方表上的每個代號都寫；研究 DB 當天沒有這個代號的上櫃日線時 `instrument_id` 留 NULL、計入 `unmatched`，不建標的（代號對照同 #1075 那一節）。
- **整天失敗、不寫**：`totalCount` 和實際讀到的格數不符、空表、回應的 `date` 或表內民國日期不是請求日、欄名不是上面的 8 欄、`序號` 不是 1～n、讀不懂的格（不是 `代號&nbsp;名稱`、代號重複）。**檔數不是 50 照寫**：輸出的 `not_50` 與 `not_50_days`（日期與檔數）逐日列出，否則量不到真的缺檔。
- **納入與剔除不另存**：研究工具用相鄰兩個交易日的名單相減，**以 `symbol` 比，不用 `instrument_id`**：成分股停牌那天研究 DB 沒有它的日線，`instrument_id` 是 NULL。

**跑法**（`IMG`、`R` 同 #1075 那一節；開跑前 `df -h /` 至少 5 GiB 可用，研究 volume 沒有別的寫入者；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 先升到 0049；沒升時 tpex50-daily 拒跑（index_constituents_daily is missing）；研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1134-tpex50 "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli valuation backfill --feed tpex50-daily --start 2010-04-30 --end <日線截止日> > /data/logs/tpex50.json 2> /data/logs/tpex50.err; echo $? > /data/logs/tpex50.exit'
```

**已知限制**：

- **沒有公告日與異動原因**：櫃買中心沒有公告定審結果（新聞稿 0 則），最早的官方證據是生效那天的名單。研究上只能用 T 以前（含 T）的名單、T+1 執行，**不能研究公告後、生效前那段**；登記假設時寫明。
- **2009-01～2010-04-29 拿不到**：指數基期 2008-12-31，端點從 2010-04-30 才有名單。
- **名單是當天的**：含之後下市、轉板的公司；OpenAPI `tpex50_constituents` 只有當天、沒有歷史，不用。
- **2 天沒有名單**：2010-07-06、2012-04-24 官方回 `stat ok`、`totalCount 0`、空表（表內民國日期是請求日），重問一樣；照規則整天失敗、不寫。研究 DB 這兩天有上櫃日線，前後一個交易日的名單相同。所以每次一般模式重跑都會再問這 2 天，結束是 `requested 2`、`failed 2`、exit 2，不是 0；其他日子 `done_before`。AC-3 的覆蓋表相減時跳過這兩天，用前後兩個有名單的交易日比；之後的研究工具要用時，在登記段寫明同一個做法。

**實測**（2026-12-03，[AC 讀回](https://github.com/YiCheng0608/stock-lab/issues/1134#issuecomment-7370599994)；image `v1.2.92`，研究 DB 日線截止日 2026-11-13）：

- **`init-db`**：0052 → 0054，1 小時 51 分。之後 DB 是 WAL、旁邊沒有 `-shm`，當時讀回時 volume 不加 `:ro`、連線用 `mode=ro`；現在用[讀研究 DB 的入口](#讀研究-db-的入口)。
- **回補**：`--start 2010-04-30 --end 2026-11-13`，`sessions` 4,055、`requested` 4,055、`success` 4,053、`failed` 2（上一條）、`inserted` 202,650、`not_50` 0、`unmatched` 159；3 時 57 分（約 3.5 秒／日，白天跑完，沒有等待）。`--reapply` 0 個請求、73 秒，`unchanged` 202,650；一般模式重跑 `requested 2`、11 秒。
- **大小**：`stock.db` 增加 42,311,680 bytes（約 40 MiB）；raw 4,055 個回應（每個約 1.4 KB）各帶一個 `.meta.json`。
- **核對**：2010-04-30、2013-06-28、2018-06-29、2021-04-16、2021-04-19 和 #1130 存的官方回應逐列比，0 差異；`PRAGMA integrity_check` ok、`foreign_key_check` 0 列（整庫檢查約 50 分鐘）。
- **`unmatched` 159 列**：34 個代號，研究 DB 都有它的 TPEx 標的，只是那天沒有日線（停牌）；最多的是 5371 中光電 28 列。8349 2016-04-25 的名稱原文含兩個 U+FFFD（官方回應就是這樣），照存。
- **覆蓋**：每天都是 50 檔，每年納入數＝剔除數。7 月第一個交易日的 50 檔，研究 DB 當天都有日線；之後下市、轉板的檔數看當天列的 `instrument_id` 對應標的現在的 `status`。

  | 年 | 交易日 | 納入／剔除 | 7 月第一個交易日 | 有日線 | 之後下市 | 之後轉板 |
  | --- | ---: | ---: | --- | ---: | ---: | ---: |
  | 2010 | 173 | 8 | 2010-07-01 | 100% | 4 | 2 |
  | 2011 | 247 | 12 | 2011-07-01 | 100% | 5 | 1 |
  | 2012 | 249 | 17 | 2012-07-02 | 100% | 8 | 0 |
  | 2013 | 246 | 17 | 2013-07-01 | 100% | 8 | 2 |
  | 2014 | 248 | 15 | 2014-07-01 | 100% | 9 | 2 |
  | 2015 | 244 | 21 | 2015-07-01 | 100% | 8 | 2 |
  | 2016 | 244 | 16 | 2016-07-01 | 100% | 6 | 2 |
  | 2017 | 246 | 12 | 2017-07-03 | 100% | 4 | 2 |
  | 2018 | 247 | 14 | 2018-07-02 | 100% | 3 | 3 |
  | 2019 | 242 | 15 | 2019-07-01 | 100% | 4 | 2 |
  | 2020 | 245 | 13 | 2020-07-01 | 100% | 2 | 1 |
  | 2021 | 244 | 15 | 2021-07-01 | 100% | 2 | 1 |
  | 2022 | 246 | 15 | 2022-07-01 | 100% | 1 | 1 |
  | 2023 | 239 | 16 | 2023-07-03 | 100% | 1 | 2 |
  | 2024 | 242 | 9 | 2024-07-01 | 100% | 1 | 0 |
  | 2025 | 243 | 18 | 2025-07-01 | 100% | 1 | 0 |
  | 2026（到 11-13） | 208 | 16 | 2026-07-01 | 100% | 1 | 0 |

  交易日是有名單的日子（不含上面 2 天）；2010-04-30 不算納入。共 4,053 天，納入、剔除各 249 次。

## 臺灣50、中型100 成分股調整（#1149）

研究 DB 的臺灣50（`TW50`）、臺灣中型100（`TWMC100`）每次定審與臨時調整的納入、刪除與候補（`index_constituent_changes`），讓「成分股納入、剔除前後」這類假設在上市這一側登記得了。來源是臺灣指數公司（TIP）網站的技術通知，算新來源，使用者同意只當研究 DB 來源；端點、欄位、挑公告的規則、整份失敗的條件與可得時點見 [DATA_SOURCES](../DATA_SOURCES.md#臺灣50臺灣中型100-成分股調整)。正式 DB 只有 0052 建的空表，不寫入。**TIP 的公告原檔不進 repo**，只留在研究 volume 的 raw。

**feed**：`valuation backfill --feed tip-notices`（[`worker.tip_notices`](../../backend/worker/tip_notices.py)；只在指名時跑，不加 `--feed` 的七個逐交易日 feed 不含它）。它讀年清單與每份公告，不是逐交易日的 JSON 表，所以另開模組，間隔、等待時段、manifest 與 raw 讀法沿用 [`valuation_backfill`](#股價淨值比與發行股數1075)。

1. 每年 1 頁中文清單（`--start` 的年份起，最早 2002；`--end` 的年份止），1 個請求。清單在那年結束後抓的就不再請求，當年的每次都再請求（看 manifest 記的這次抓取時間 `fetched_at`，不看 raw 列的時間：內容相同時 raw 列沿用第一次的）。
2. 依標題挑出定審與臨時公告，網站檔案日期在 `--start`～`--end` 的才下載：每份 `/tw` 檔 1 個請求。
3. `.doc`（`olefile`＋自己解 piece table）、`.docx`（標準函式庫 `zipfile` 讀 `word/document.xml`）或 PDF（`pypdf` layout 模式）抽文字，只寫臺灣50、中型100 兩段。各種版面的判讀規則（含 #1177 補的 2003～2007 定審、PDF 頁碼與分欄、臨時公告的表格）見 [DATA_SOURCES](../DATA_SOURCES.md#臺灣50臺灣中型100-成分股調整)。

- **manifest**：每年清單一列、每份公告一列 `ingestion_runs`（`run_type=valuation_backfill_day`、`request_key=valuation_backfill:tip-notices:list:<年>`／`valuation_backfill:tip-notices:<id>`）；公告的 `metadata_json` 記 raw id、標題、類別、`kind`、格式、公告日、生效日與計數，失敗時記 `error`。`success` 的公告重跑不再請求（`done_before`）；請求失敗的重跑會再請求（回 200 但不是 `.doc`、`.docx`、PDF 的也是，例如錯誤頁：不存 raw）；檔案拿到了、讀不懂而失敗的，重跑改讀已存的 raw、不送請求（`reapplied`），留給人工判讀或修 parser。`--reapply` 完全不送請求，清單與公告都讀已存的 raw 重寫，沒有差異時 `changed 0`；沒有 raw 的計 `not_answered`。
- **raw**：`raw/tip/<抓取日>/<sha256>.json`（檔案存成 `.json.gz`，#1439），內容是 JSON 包著回應原文的 base64（`url`、`bytes`、`sha256`、`base64`），讀回時比對 SHA-256。
- **寫入**：一份公告一個 commit，整份寫入或整份不寫；同一份公告重讀時以 `source_doc_id` 對齊，多的刪、少的補、變的改。`instrument_id` 是公告日（休市時取之前 14 天內最後一個交易日）有這個代號上市日線的標的，沒有就留空、計 `unmatched`（列數；代號列在 `unmatched_codes`），不建標的。
- **請求規則**：同一 host 間隔至少 3.5 秒（`taiwanindex.com.tw` 與 `backend.taiwanindex.com.tw` 各算；兩者也在 `sources.OFFICIAL_HOST_MIN_INTERVAL_SECONDS`，`fetch_json` 對 429／5xx／傳輸錯誤的內部重試一樣隔 3.5 秒）；台北 21:15～23:30 與偶數整點前後 10 分鐘（news）不送，程序等到窗口結束再送；同一 host 連續 5 個請求失敗就停（`aborted`、`partial`）。只在有 `research-db.json` 的 DB 跑，否則 `refused`、exit 2；持有維護模式。
- **輸出**：`requests` 是送出請求的次數，`fetch_json` 內部的重試（每次最多再 2 次）另計、不在數字裡。`feeds.tip-notices` 記清單（`list_*`）、`listed`、`picked`（`periodic`、`ad_hoc`）、`requested`、`reapplied`、`success`、`without_rows`（臨時公告沒提到這兩個指數）、`failed` 與 `failed_notices`（id、網站日期、`kind`、原因）、列數與 `unmatched`、`formats`（`doc`／`docx`／`pdf` 份數）、`waited_seconds`。

**跑法**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1149 的 backend image；R 同「跑一批」。開跑前 df -h / 至少 5 GiB，docker ps 沒有別的研究 volume 寫入者
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1149-tip "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli valuation backfill --feed tip-notices --start 2002-01-01 --end <今天> > /data/logs/tip.json 2> /data/logs/tip.err; echo $? > /data/logs/tip.exit'
# 修好 parser 後（#1177）：先 --reapply（0 個請求）讀已存的 raw，再不加 --reapply 跑一次，只重問請求失敗與沒存 raw 的公告（#1149 時的 2 份 .docx）
```

**實測**（2026-11-30 回補 2002-01-01～2026-11-30，2026-12-01 #1177 重讀）：
- **請求與耗時**：第一次 289 個請求（清單 25、公告 264），16 分 52 秒，沒有等待；#1177 的 `--reapply` 0 個請求，補跑 3 個（當年清單、2 份 `.docx`）。
- **raw**：`raw/tip/` 約 29 MB（580 個檔）。
- **公告與列數**：264 份公告 `success` 222（含 0 列的）、`failed` 42（留給人工判讀，原因見 [#1177 回報](https://github.com/YiCheng0608/stock-lab/issues/1177#issuecomment-7326048881)）；2,404 列，`instrument_id` NULL 44 列（39 列的公告日在研究 DB 日線起日 2004-02-11 之前）。

**覆蓋**：2003～2026 每年都有事件，納入、刪除各 537 筆（臺灣50 107、中型100 430），生效日起 14 天內有日線的占 97.0%（2003 年 0%：還沒有日線）；逐年表見 [#1149 AC-3 回報](https://github.com/YiCheng0608/stock-lab/issues/1149#issuecomment-7329661831)。

**已知限制**：

- **只有異動**：沒有完整名單，也沒有 2002 年發布時的初始名單，重建不出某天的成分股；事件研究只用事件本身。
- **可得時點**：研究工具只用「`announced_date` 與 `site_file_date` 較晚的一天 < T」的公告；生效日照公告存，遇休市由研究工具取下一個交易日。
- **臨時公告**：多數是「指數／變動／生效日」表格裡的散文句，照句型讀（#1177）；只寫名稱不寫代號（2024 年起的 PDF 多半如此）、句型不認得、異動寫在表格外、合併案讀不到異動、先公告刪除而替補另一則才公告（納入與刪除檔數不等）的，整份失敗、留給人工判讀，不從名稱猜代號。有「延期」的段落寫成沒有 `effective_date` 的列，等後續公告再寫一列。
- **公告原檔不進 repo**：測試的 `.doc`、`.docx`、PDF 與清單頁由測試自己產生（[`test_tip_notices.py`](../../backend/tests/test_tip_notices.py)）；真檔只在研究 volume 的 raw 與 `evidence/1130/`。

## 投信基金持股（#1312）

投信基金的台股持股（`fund_holdings`，SITCA 基金投資明細的季占淨值 1% 以上與月前十大），讓「基金持股水準與變化」這類假設登記得了。來源、表的欄位、抓法、可得日與限制見 [DATA_SOURCES](../DATA_SOURCES.md#投信基金持股)。和其他研究表不同，**正式 DB 也寫**：daily 的 `fund_holdings` 步驟每天看一次網站下拉、有新期才抓（[SCHEDULING](SCHEDULING.md#投信基金持股)），因為公會每加一期就刪最舊一期。研究工具裡只有 `round40_research`（第四十輪 BA1，#1386）讀它（月前十大的 AA1，讀法見[研究工具的日線排除清單](#研究工具的日線排除清單)「誰讀這份清單」那一項與 [evidence.md「第 2 步的工具」](../spec/evidence.md#第-2-步的工具)）；能用的研究段要從 2021-12 起另訂（[第四十輪](../spec/evidence.md#第四十輪ba1)第 10 點）。

**命令**：[`worker.fund_holdings`](../../backend/worker/fund_holdings.py)（[CLI](CLI.md#現有-worker-cli)）。

- `fund-holdings backfill --from YYYY-MM --to YYYY-MM [--disclosure quarterly|monthly]`：從網路抓範圍內網站下拉還有的期，季表先、舊的先；已完成（九類都 `success` 或 `not_offered`）的期不再抓，失敗的類型下一次重抓。只在研究 DB 跑（沒有 `research-db.json` 就 `refused`、exit 2），持有研究 volume 的維護模式。
- `fund-holdings collect`：daily 步驟的同一個函式，手動補抓用（手動跑時不受 daily 的請求總時限與步驟期限限制，見 [SCHEDULING](SCHEDULING.md#投信基金持股)）。不持有維護模式：daily 或本節的研究 DB 回補還在跑時不要手動跑，否則同一個 DB 會有兩個寫入者。
- `fund-holdings reread [--fallback-raw-dir DIR] [--from YYYY-MM] [--to YYYY-MM]`：**0 個請求**，讀本 volume 與 `DIR`（另一個 volume 的 `raw`，唯讀掛）的 `raw/sitca` 寫入。每個單位（揭露 × 期 × 類型）取核對得過的最新一份查詢回應寫入；那一份只在 `DIR` 時，先照同一個相對路徑複製進本 volume（連 `.meta.json`）並建 `raw_payloads` 列，其他檔（換年月的回應、較舊或核對不過的回應）不複製。下拉沒有的類型記 `not_offered`；`first_seen_at` 取 raw 記的與 DB 已有的較早者。兩份 DB 都能跑，持有該 volume 的維護模式。
- **manifest**：每一期一列 `ingestion_runs`（`run_type=fund_holdings`、`request_key=fund_holdings:<disclosure>:<YYYY-MM>`，`metadata_json` 記 `first_seen_at` 與九類的狀態），每一期每一類一列（`…:<類型>`：`success`／`not_offered`／`failed`，記 raw id 與計數）。一類一個 commit，中斷後重跑就是續跑。
- **輸出**：一個 JSON。`requests`、`switches`（換年月的 POST）、`periods`、`done_before`、`units_success`、`not_offered`、`failed` 與 `failed_units`（前 20 個與原因）、`funds`／`rows`／`taiwan_rows`／`matched`／`unmatched`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`by_period`（每期每類的基金數、列數、台股列數、對不到的列數與代號，`not_offered`、`failed` 照列）、`waited_seconds`、`duration_seconds`，`records` 是寫入的列數；`collect` 另有 `new_periods`、`available_filled` 與 `out_of_time`（daily 的步驟期限到了），沒有要抓的期時 `status` 是 `no_data`。有失敗的類型時是 `partial`、exit 2。回報各期、各類型的數字以表的 SQL 為準（下面），命令輸出只當進度。

**研究 DB 的回補**（估計約 810 個請求、2.5 小時，raw 約 550 MB；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1312 的 backend image；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 開跑前 df -h / 至少 5 GiB 可用；不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑（回補怎麼跑）
docker run -d --name research-1312-funds "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli fund-holdings backfill --from 2021-10 --to 2026-12 > /data/logs/funds.json 2> /data/logs/funds.err; echo $? > /data/logs/funds.exit'
```

**正式 DB 寫入同樣的期**（部署後由統籌執行，0 個請求；研究 volume 唯讀掛）：

- **先確認研究 DB 沒有 `failed` 的單位**（下面「各期列數」第三段 SQL 回 0 列）。有的話先在研究 DB 重跑同一段 `backfill`（只重抓沒完成的類型），核對一直不過的類型在本單回報，不帶進正式 DB。
- **按年分段**：reread 把範圍內每個單位要寫的回應讀進記憶體，峰值約是範圍內 raw 的 3.65 倍（#1320 review 實測），全範圍約 2 GB；一年約 110 MB raw、峰值約 400 MB，所以一年一段、`--memory 1g`。某一年 exit 不是 0 就停下來看輸出，不往下跑。
- 複製進正式 volume 的只有每個單位寫入的那一份回應，少於研究 volume 的 raw 總量（約 550 MB）；開跑前看正式 volume 的可用空間。

```bash
# IMG＝正式在跑的 image（docker inspect -f '{{.Config.Image}}' stock-lab-api-1）；不在台北 21:15～23:30 起跑
# 每一段持有正式 volume 的維護模式，期間 daily／news 記 skipped
for Y in 2021 2022 2023 2024 2025 2026; do
  docker run --rm --network none --memory 1g \
    -v stock-lab_stock-data:/data -v stock-lab-research:/research:ro "$IMG" \
    python -B -m worker.cli fund-holdings reread --fallback-raw-dir /research/raw \
    --from "${Y}-01" --to "${Y}-12" || break
done
```

**各期列數**（AC-2 的回報與兩份 DB 的比對用；DB 以唯讀開）：

```sql
select period, disclosure, fund_type, count(distinct fund_name) funds, count(*) rows,
       sum(asset_kind in ('國內上市','國內上櫃','國內興櫃')) taiwan_rows,
       sum(asset_kind in ('國內上市','國內上櫃','國內興櫃') and instrument_id is null) unmatched
from fund_holdings group by 1, 2, 3 order by 1, 2, 3;
-- not_offered 的類型
select request_key from ingestion_runs where run_type = 'fund_holdings' and status = 'not_offered';
-- 沒完成的單位（正式 DB reread 前要是 0 列）
select request_key, status, error from ingestion_runs
where run_type = 'fund_holdings' and request_key like 'fund_holdings:%:%:%'
  and status not in ('success', 'not_offered');
```

**實跑**（2026-12-08，image `stock-lab-backend:v1.2.108`）：

- **研究 DB 回補**：月表、季表分兩個容器跑（`research-1312-funds-monthly`、`research-1312-funds-quarterly`），都是 exit 0、`status: success`、`failed` 0。
  - 月表（[回報 7504553165](https://github.com/YiCheng0608/stock-lab/issues/1312#issuecomment-7504553165)）：61 期（2021-10～2026-10），569 個請求（換年月 61 次）、3,805 秒；`units_success` 507、`not_offered` 42；`inserted` 268,631 列，台股 138,422 列，對不到標的 818 列。
  - 季表（[回報 7506271528](https://github.com/YiCheng0608/stock-lab/issues/1312#issuecomment-7506271528)）：20 期（2021-12～2026-09），187 個請求（換年月 20 次）、4,043.5 秒（等待 1,187.5 秒）；`units_success` 166、`not_offered` 14；`inserted` 255,950 列，台股 121,354 列，對不到標的 404 列。
  - 全表 81 期、524,581 列、台股 259,776 列、對不到標的 1,222 列。`not_offered` 全是 `AL11`（2025-03 以前網站下拉沒有這一類）。
- **正式 DB 重讀**（[回報 7506906547](https://github.com/YiCheng0608/stock-lab/issues/1312#issuecomment-7506906547)）：照上面「正式 DB 寫入同樣的期」，2021～2026 六段共約 4 分 46 秒，六段都 exit 0、`requests` 0。兩邊（期 × 揭露 × 類型）673 個單位的基金數、列數、台股列數都相同，`not_offered` 是同一批 56 個。
- **正式 DB 的 `instrument_id` 只對得到正式 DB 有日線的期間**：代號照「日線涵蓋該期月底、或前後 7 天內」對標的（[DATA_SOURCES](../DATA_SOURCES.md#投信基金持股) 的 `instrument_id`），正式 DB 個股與 ETF 的日線從 2024-09-30 起，所以 2021-10～2024-08 的台股列在正式 DB 都留空。對不到標的的列數：研究 DB 1,222、正式 DB 137,829，差異全在 2021-10～2024-08 的 35 期，2024-09 起的 26 期每個單位都相同（同一則回報）。這是正式 DB 的日線深度，不是讀錯；研究用研究 DB 的表。

## 基金規模、申購買回與基金事件（#1422）

研究 DB 的 `fund_flows_monthly`（SITCA 基金資料彙總表 `IN2201` 的 AA1，一個級別一個月一列：規模、淨值、單位數、受益人數、當月申購與買回）與 `fund_events`（`IN2104` 的基金成立、更名、合併、被併、清算等事件），讓 BA3（基金資金大量流出後被迫賣出的股票，之後反轉）登記得了。來源、欄位、抓法、核對與限制見 [DATA_SOURCES「基金規模與申購買回」](../DATA_SOURCES.md#基金規模與申購買回)。**正式 DB 只有 0067 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。研究工具本單不改；和 `fund_holdings` 的接法（統編去尾碼＋名稱比對）由研究工具做。

**命令**：[`worker.fund_flows`](../../backend/worker/fund_flows.py)（[CLI](CLI.md#現有-worker-cli)）。三個都只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求）。

- `fund-flows backfill --from YYYY-MM --to YYYY-MM [--feed flows|events]`：`flows` 抓範圍內網站下拉有的期（舊的先；每期換年月 1 個＋AA1 1 個請求，頁面已在那個年月時免換），`events` 抓範圍涵蓋的年（一年 1 個請求）；`--feed` 可重複，未指定兩個都抓。已 `success` 的期不再抓、`failed` 的下次重抓；年要在隔年 2 月 1 日（台北）以後抓過才不再抓（之前每次都重抓，晚登錄的事件才不會漏，[DATA_SOURCES](../DATA_SOURCES.md#基金規模與申購買回)）。持有研究 volume 的維護模式。
- `fund-flows reread [--fallback-raw-dir DIR] [--from YYYY-MM] [--to YYYY-MM]`：**0 個請求**，讀本 volume 與 `DIR` 的 `raw/sitca`（只認 `sitca_in2201_v1`、`sitca_in2104_v1`，`fund_holdings` 的檔計在 `other_files`），每期、每年取核對得過的最新一份寫入；那一份只在 `DIR` 時先複製進本 volume。`--from`／`--to` 限期別，年取前四碼。持有維護模式。
- `fund-flows coverage`：只讀，印每期的級別數、基金數（`fund_base_id`）、規模合計與事件類別計數。
- **manifest**：每期一列 `ingestion_runs`（`run_type=fund_flows`、`request_key=fund_flows:in2201:AA1:<YYYY-MM>`），每年一列（`fund_flows:in2104:<YYYY>`）；`metadata_json` 記 raw id 與 `raw_sha256`、`first_seen_at`（期）、`fetched_at`（年），以及級別數、基金數、各列規模合計 `aum_twd_rows`、總計列的規模 `aum_twd_total_row`、空級別數（期）或事件類別計數（年）。一期、一年一個 commit，中斷後重跑就是續跑。
- **輸出**：一個 JSON。`requests`、`switches`、`aborted`（連續 3 個請求失敗）、`periods`／`periods_success`／`done_before`、`years`／`years_success`／`years_done_before`、`failed` 與 `failed_units`、`rows`、`events`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`available_filled`、`by_period`（每期的版面欄數、級別數、基金數、`aum_twd_rows`、`aum_twd_total_row`、`raw_sha256`）、`by_year`（事件數、重複、`by_event`、`unknown_events`、`raw_sha256`）、`waited_seconds`、`duration_seconds`。有失敗或停下時 `partial`、exit 2。重抓一期或一年時，那期、那年的列都會改指新的 raw，所以是 `updated`；`reread` 讀同一份 raw 重跑是 `changed 0`。

**研究 DB 的回補**（估計約 130 個請求、15～20 分鐘，raw 約 40 MB；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1422 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run -d --name research-1422-flows "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli fund-flows backfill --from 2021-09 --to 2026-12 --feed flows > /data/logs/fund-flows.json 2> /data/logs/fund-flows.err; echo $? > /data/logs/fund-flows.exit'
docker run -d --name research-1422-events "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli fund-flows backfill --from 2021-01 --to 2026-12 --feed events > /data/logs/fund-events.json 2> /data/logs/fund-events.err; echo $? > /data/logs/fund-events.exit'
# 第二個等第一個結束再起（同一個 volume 的維護模式，同時起會 exit 75）
```

**研究 DB 的實跑**（2026-12-09，image `t1422-backend:1f13cda6`，[#1422 結案 7557439472](https://github.com/YiCheng0608/stock-lab/issues/1422#issuecomment-7557439472)；證據在 `<資料目錄>/evidence/1422/`，有 `SHA256SUMS`）：

| 步驟 | 時間（台北） | 結果 |
| --- | --- | --- |
| `init-db` 0066→0067 | 19:34:48～21:33:14 | exit 0，約 1 小時 58 分（只建兩張空表，時間花在讀 27 GB 的 DB） |
| `flows` 一期（2021-09） | 23:36:46～23:37:00 | `success`，3 個請求，14.1 秒，172 個級別、134 支基金 |
| `flows` 全段（`--to 2026-11`） | 23:37:59～23:45:24 | exit 0，`success`；網站下拉只到 2026-10，實收 61 期（2021-09 已完成，`done_before` 1）；123 個請求（61 個換年月），441.7 秒，`waited_seconds` 0，`failed` 0 |
| `events`（`--from 2021-01 --to 2026-12`） | 23:45:24～23:45:51 | exit 0，`success`；7 個請求，23.6 秒，6 年 6,204 筆（2022 年有 2 筆完全相同，`duplicates` 2，只存一筆） |

- **覆蓋**：`fund_flows_monthly` 12,260 列，2021-09～2026-10 共 62 期、140 支基金（`fund_base_id`）、302 個級別代號；每期 172～257 個級別、134～138 支基金。62 期 × 7 欄（規模、單位數、三種受益人數、申購、買回）的「各列加總 − 總計列」都是 0。`ingestion_runs` 62＋6 筆全部 `success`，`raw_payloads` 68 份和 manifest 逐份相符。
- **版面**：2021-09～2022-07 是 17 欄，2022-08 起 18 欄（[DATA_SOURCES](../DATA_SOURCES.md#基金規模與申購買回)）。
- **事件**：各年 827／1,370／592／745／1,313／1,357 筆。2026 年要 2027-02-01 以後重抓才完整（`fund-flows backfill --feed events --from 2026-01 --to 2026-12`，程式會照「隔年 2 月 1 日」的規則重抓）。來源寫的 `基金級別消滅`（21 筆）照存；這次實跑時還不在程式的事件清單裡，所以列在 `unknown_events`，[#1744](https://github.com/YiCheng0608/stock-lab/issues/1744) 起已在清單裡。
- **和 `fund_holdings` 對照**（AC-3）：2021-10～2026-10 的 61 期，每期 AA1 的基金數相同，照 DATA_SOURCES 的三步名稱比對全部一對一（2021-09 `fund_holdings` 沒有 AA1）。基金層級「申購−買回」對「單位數變化 × 兩期淨值平均」：台幣級別、規模 1 億元以上的 9,497 組，差占規模 p50 0.031%、p95 0.387%，98.94% 在 1% 內。
- **基金消失**：最後一期前就不在 `IN2201` 的 AA1 基金 2 支，都用統編對到 `IN2104` 的結束事件（清算 1、被併 1）。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 每期級別數、基金數、規模合計，對 manifest 記的總計列（AC-2）
select f.period, count(*) classes, count(distinct f.fund_base_id) funds, sum(f.aum_twd) aum,
       json_extract(sl_json(r.metadata_json), '$.aum_twd_total_row') total_row,
       json_extract(sl_json(r.metadata_json), '$.raw_sha256') raw_sha256
from fund_flows_monthly f
join ingestion_runs r on r.request_key = 'fund_flows:in2201:AA1:' || f.period
group by f.period order by f.period;
-- 沒完成的期與年
select request_key, status, error from ingestion_runs
where run_type = 'fund_flows' and status <> 'success';
-- 事件類別計數（AC-4）
select strftime('%Y', event_date) y, event, count(*) from fund_events group by 1, 2 order by 1, 2;
-- AA1 基金在範圍內的清算、合併、被併（用統編去尾碼對）
select e.event, count(distinct e.fund_base_id) from fund_events e
where e.event in ('基金清算', '基金合併', '基金被併', '基金級別消滅')
  and e.fund_base_id in (select fund_base_id from fund_flows_monthly)
group by 1;
```

- **基金層級的月流量**：`sum(subscription_twd − redemption_twd)` group by（`period`, `fund_base_id`）。和「單位數變化 × 兩期淨值平均」對照時，用同一個 `fund_id` 相鄰兩期的 `units` 與 `nav_twd`。

## 上市鉅額交易（#1436）

研究 DB 的 `block_trades`（TWSE `BFIAUU` 單一證券，一筆鉅額成交一列：日期、代號與名稱、交易別、交割期別、成交價、股數、金額），讓 B-a（鉅額溢價成交）登記得了：每檔每天鉅額的價格、量，以及對前一日收盤的溢價由研究工具算（本單不算報酬）。只有上市；來源、欄位、版面、可得時點與限制見 [DATA_SOURCES「鉅額交易」](../DATA_SOURCES.md#鉅額交易)。**正式 DB 只有 0068 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.block_trades`](../../backend/worker/block_trades.py)（[CLI](CLI.md#現有-worker-cli)）`block-trades backfill [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--reapply] [--max-requests N]`。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **問哪些日子**：研究 DB 有上市（`TWSE`）股票、`ipo` 或 ETF 日 K 的日子，2005-04-04 起、到台北昨天為止。休市日來源也回 `stat` OK、0 列，所以日曆不取自來源。
- **manifest**：每天一列 `ingestion_runs`（`run_type=block_trades_day`、`request_key=block_trades:<YYYY-MM-DD>`、`source=twse_bfiauu`），`records` 是列數；`metadata_json` 記 `raw_payload_id`、版面（`layout`：`no_kind`／`kind_settlement`／`kind`）、總計列（`total`：股數、金額；沒有總計列是 `null`）、寫入計數與對不到的代號。0 列的日子也是 `success`、`records` 0。一天一個 commit，中斷後重跑就是續跑；`failed` 的日子下次先重讀留下的回應、讀不懂才重問。
- **每列**：`source=twse_bfiauu`、`data_as_of`（成交日）、`raw_payload_id` 與 `row_number`（在回應裡的位置；兩筆成交可以完全相同，都存）。代號當天沒有上市日 K 的列 `instrument_id` 是 NULL，存原代號與名稱。
- **`--reapply`**：只重讀已 `success` 的日子留下的回應、重寫那天的列，不送請求；其他日子只算進 `not_reapplied`、不動。`failed` 的日子仍是 `failed`，之後一般重跑先重讀它留下的回應、讀不懂才重問；沒問過的日子不建 run，之後一般重跑照常問。
- **輸出**：一個 JSON。`status`（`success`；有失敗、被停或中止是 `partial`）、`start`／`end`（實際問的範圍）、`sessions`、`before_first_date`（`--start` 早於 2005-04-04 時，之前被略過的交易日數）、`requests` 與 `requested`（兩者都是送出的請求數，永遠相等）、`done_before`、`reapplied`、`not_reapplied`、`reread`、`success`、`empty_days`、`failed` 與 `failed_days`、`stopped` 與 `not_asked_after_stop`（停下後沒問的天數）、`aborted`、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`unmatched` 與 `unmatched_codes`（代號→列數）、`layouts`（每種版面的天數與第一天、最後一天）、`no_total_days`、`duration_seconds`。stderr 每 100 天印一行進度。

**研究 DB 的回補**（約 5,320 個請求；實跑約 8.5 小時，含偶數整點與 21:15～23:30 的暫停；raw 約 8.4 MB；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1436 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run -d --name research-1436-block "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli block-trades backfill > /data/logs/block-trades.json 2> /data/logs/block-trades.err; echo $? > /data/logs/block-trades.exit'
# 分批：加 --max-requests N，或 --start／--end 限範圍；重跑只問還沒成功的日子
```

**研究 DB 的實跑**（2026-12-10，master `5183b824`；[AC-2](https://github.com/YiCheng0608/stock-lab/issues/1436#issuecomment-7591770470)、[AC-3](https://github.com/YiCheng0608/stock-lab/issues/1436#issuecomment-7591772298)、[AC-4](https://github.com/YiCheng0608/stock-lab/issues/1436#issuecomment-7591773269)）：

- **跑的情形**：`init-db` 0067→0068 約 2 小時 48 分。`block-trades backfill` 2005-04-04～2026-11-13 跑了 30,550 秒：
  - 5,316 個交易日，5,316 個請求，`success` 5,316；
  - `failed` 0、`stopped`／`aborted` null；
  - `rows` 86,218，`no_total_days` 0；
  - 0 列的日子 444 天，2005～2008 共 428 天，2009 年以後 16 天。
- **交易日**：問的 5,316 天和研究 DB TAIEX（`twse_index`）同期間的交易日逐日相同。
- **版面**：`no_kind` 2005-04-04～2007-05-25（532 天）、`kind_settlement` 2007-05-28～2011-12-16（1,140 天）、`kind` 2011-12-19 起（3,644 天）。
- **出處**：每列都有 `source`、`data_as_of`、`raw_payload_id`。raw 5,316 檔、8,403,883 bytes，重算 sha256 和 `raw_payloads.sha256` 全部相同。manifest 在資料目錄 `evidence/1436/manifest.tsv`，不進 repo。
- **依年**：之後下市＝對到的標的今天不是 `active`；對不到＝當天沒有上市日 K、`instrument_id` NULL。

  | 年 | 列數 | 代號數 | 之後下市 | 對不到（代號／列） |
  | --- | ---: | ---: | ---: | ---: |
  | 2005（4/4 起） | 104 | 41 | 2 | 1／1 |
  | 2006 | 101 | 44 | 9 | 2／3 |
  | 2007 | 249 | 110 | 14 | 1／1 |
  | 2008 | 1,217 | 153 | 21 | 1／2 |
  | 2009 | 1,179 | 159 | 29 | 3／3 |
  | 2010 | 1,842 | 172 | 24 | 2／3 |
  | 2011 | 2,317 | 219 | 21 | 12／25 |
  | 2012 | 2,815 | 247 | 22 | 7／11 |
  | 2013 | 3,593 | 282 | 31 | 4／30 |
  | 2014 | 4,116 | 312 | 29 | 8／27 |
  | 2015 | 3,885 | 284 | 26 | 5／31 |
  | 2016 | 4,636 | 315 | 21 | 28／203 |
  | 2017 | 5,645 | 330 | 19 | 32／148 |
  | 2018 | 5,785 | 344 | 22 | 28／88 |
  | 2019 | 5,185 | 325 | 18 | 15／65 |
  | 2020 | 4,908 | 315 | 11 | 15／68 |
  | 2021 | 5,271 | 330 | 6 | 15／48 |
  | 2022 | 5,541 | 311 | 4 | 13／65 |
  | 2023 | 6,197 | 301 | 5 | 10／316 |
  | 2024 | 7,248 | 321 | 5 | 8／33 |
  | 2025 | 7,438 | 318 | 3 | 11／56 |
  | 2026（到 11/13） | 6,946 | 315 | 2 | 11／37 |

- **對不到的列**：共 90 個代號、1,264 列，大多是 REIT（`01xxxT`，8 檔 629 列）、舊式權證、特別股、ETF、TDR。一般股票代號 12 檔 15 列，都是研究 DB 在那天剛好缺該股的日 K（前後交易日都有），例如 `3701` 2009-06-23、`6464` 2018-11-22、`9928` 2019-08-26。研究工具要用這些列時依 `symbol` 接，不要只看 `instrument_id`。
- **抽樣核對**：
  - #1428 的 2010-01、2023-01、2005-04-04 相符；2016-01 多出週六補行交易日 1/30 的 8 列，其餘逐日相同。
  - 抽 3 天逐列對原回應：32 列不符 0。
  - 鉅額股數大於同日日線成交股數：對到標的、當天有日 K 的 51,500 組全查，0 組。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 依年：筆數、檔數、之後下市的檔數（AC-2）
select strftime('%Y', b.trade_date) y, count(*) rows_, count(distinct b.symbol) codes,
       count(distinct case when i.status <> 'active' then b.instrument_id end) not_active,
       sum(b.instrument_id is null) unmatched_rows
from block_trades b left join instruments i on i.id = b.instrument_id
group by 1 order by 1;
-- 沒完成的日子
select request_key, status, error from ingestion_runs
where run_type = 'block_trades_day' and status <> 'success';
-- 版面的起訖
select json_extract(sl_json(metadata_json), '$.layout') layout, min(run_date), max(run_date), count(*)
from ingestion_runs where run_type = 'block_trades_day' and status = 'success' group by 1;
-- 鉅額股數對同日日線成交股數（日線含鉅額，AC-4）
select b.trade_date, b.symbol, sum(b.shares) block_shares, m.volume
from block_trades b join market_bars m
  on m.instrument_id = b.instrument_id and m.trading_date = b.trade_date
group by b.trade_date, b.instrument_id having sum(b.shares) > m.volume;
```

## 上櫃權證與標的（#1443）

研究 DB 的 `warrants`（一檔上櫃權證一列：代號、名稱、第一天、最後一天、類型、推得的標的）與 `warrant_underlying_daily`（每個標的每天一列：認購、認售各自的檔數、成交單位、成交金額、新掛牌檔數、發行單位合計），讓 W-a（權證購售比）、W-b（權證量占標的量）登記得了；比率由研究工具算（本單不算報酬）。只有上櫃；來源、名稱格式、可得時點與限制見 [DATA_SOURCES「權證」](../DATA_SOURCES.md#權證)。**正式 DB 只有 0069 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.tpex_warrants`](../../backend/worker/tpex_warrants.py)（[CLI](CLI.md#現有-worker-cli)）`warrants backfill [--end YYYY-MM-DD] [--fallback-raw-dir DIR] [--reapply]`。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **讀什麼**：研究 DB 已存的上櫃 `dailyQuotes` raw（`raw_payloads.endpoint` 是 `.../afterTrading/dailyQuotes`），2016-07-01 起到 `--end`（未指定就是最後一份），**0 個行情請求**。本 volume 沒有的檔（2024-09-30 以後、種子列）從 `--fallback-raw-dir` 讀（唯讀掛的正式 volume）。2016-07-01 前最後一份也讀一次，用來標 `listed_before`。另外讀當天上市日 K 引用最多的那份上市行情 raw，取上市股票的名稱。**上櫃名稱是當時的，上市名稱不是**：回補段落的上市行情是 TWSE 舊頁，「證券名稱」是抓取時（今天）的名稱（[上市舊頁的名稱是今天的名稱](#下市與轉板的標的)）。
- **哪一檔權證**：一個代號出現在當天、前一份有權證列的 raw 沒有它，就是一檔新權證；所以代號重用時是兩列（`symbol`＋`first_date`）。例外：這個代號上一檔的名稱和今天一樣（標的停牌、權證跟著幾天沒列），是同一檔回來，延續原列（名稱含發行商與序號，同名就是同一檔）。名稱、類型（`call`／`put`／`bull`／`bear`）、`issued_units` 是第一天的；`last_date` 是最後出現的那天。2016-07-01 前已掛牌的 `listed_before` 是 1，`first_date` 是 2016-07-01 而不是掛牌日。
- **標的怎麼推**（`rule_version=tpex_warrants_v2`，[#1480](https://github.com/YiCheng0608/stock-lab/issues/1480)）：名稱拆成「標的簡稱＋發行商＋2 碼＋購／售／牛／熊／展＋2 碼」；拆不出（2016-06 以前的格式，例如「國泰XU」）不推，`unmatched_reason=old_name_format`。**發行商固定是末 2 個字**，其餘是標的簡稱（研究 DB 2016-07～2026-11 的新格式權證 126,627 檔，末 2 字只有 21 種，都是發行商：元大、凱基、群益、永豐、國票、統一、元富、國泰、富邦、中信、兆豐、台新、康和、麥證、日盛、第一、永昌、玉山、亞東、宏遠、合庫）。簡稱會截短（凌陽創新→「凌陽創」、千附精密→「千附精」），依序對：
  1. 當天上櫃證券名稱（當時的）與上市證券名稱（上面那份 raw 的，回補段落是今天的）裡**和簡稱完全相同**的（`match_method=name_equal`）；
  2. 沒有時，**以簡稱開頭**的名稱只有一檔（`name_prefix`）；「-KY」結尾的名稱也比去掉 -KY 的（`譜瑞-KY` 對「譜瑞」）；
  3. 當天名稱**完全對不到**（沒有相同、也沒有以它開頭的）時，才用 `tpex_warrant_issue`（現在流通的權證）：同一個「標的＋發行商」的權證（`issue_name`），否則標的名稱和簡稱相同、或以它開頭且只有一檔的（`issue_underlying`）。

  代號對到當天日 K 範圍涵蓋這天的那個標的（上市、上櫃都找）；仍對不到時 `instrument_id` 留空，`unmatched_reason` 是 `no_name_match`、`ambiguous_name`（當天名稱有兩個以上的代號就記，不再用 `tpex_warrant_issue` 挑：那是今天的表，只看得出現在哪一檔有權證，看不出當年那檔權證的標的；issue 表自己給出兩個以上代號時也記）、`no_instrument` 或 `ambiguous_instrument`。`underlying_symbol` 記推得的代號，`underlying_name` 記**簡稱**（不含發行商）。上市標的之後改過名時，當時的簡稱對不到今天的上市名稱（`tpex_warrant_issue` 也只有現名），記成 `no_name_match`；簡稱碰巧是另一檔上市股的現名時會對錯。v2 多了一種：舊簡稱若剛好是另一檔上市股**現名的開頭**（而且只有那一檔），會記成 `name_prefix` 對錯（v1 只比完全相同的長度，不會這樣）。所以上市與上櫃標的的對上比例分開看（下面的 SQL）。發行商固定末 2 字是 2026-11 以前的實況：新權證的末 2 字不在那 21 個時照樣推，但計進 `unknown_issuers`（每天的 manifest 與輸出），看到非空就回頭檢查這個前提。
- **v1 的沿革**：#1443 的 `tpex_warrants_v1` 取「名稱以它開頭、後面還留至少 2 個字給發行商」的最長名稱，截短的簡稱就退到另一檔較短的名稱、把多出來的字算成發行商（`凌陽創永豐`→凌陽 2401，應為凌陽創新 5236），約 691 檔權證、7 個標的對錯（[#1443 回報 7603822333](https://github.com/YiCheng0608/stock-lab/issues/1443#issuecomment-7603822333)）；研究 DB 用 `--reapply` 換成 v2（見下面的實跑）。
- **`tpex_warrant_issue`**：第一次跑送 1 個 OpenAPI 請求（避開台北 21:15～23:30 與偶數整點前後 10 分鐘），回應照現有格式存成 raw（`source=tpex`），`ingestion_runs` 一列（`request_key=tpex_warrants:issue`）記它的 `raw_payload_id` 與 sha256；之後的重跑讀這份，不再請求。請求失敗或讀不懂就整個 `refused`，什麼都不寫。
- **每天的彙總**：只算有標的的認購（`call_*`）與認售（`put_*`）；牛熊證只在 `warrants`。記在標的代號（`underlying_symbol`）當天有日 K 的那個標的上（上市、上櫃都找）：標的轉板後，轉板前掛牌的權證也記到新交易所的標的；找不到或有兩個時記在權證第一天的標的上。一列的成交股數、金額或發行股數沒給（`---`）時，那個合計留 NULL，不當 0 加。`*_volume` 是成交股數（權證的單位）、`*_amount` 是成交金額（元）、`*_new` 是當天新掛牌（不含 `listed_before`）、`*_issued_units` 是當天各檔發行股數的合計。`source=tpex_dailyquotes_warrant`、`data_as_of` 是那天、`raw_payload_id` 是那天的 raw。
- **manifest 與續跑**：每份 raw 一列 `ingestion_runs`（`run_type=tpex_warrants_day`、`request_key=tpex_warrants:<YYYY-MM-DD>`），`metadata_json` 記 raw 的 id、上市名稱來源的 raw id、欄位、權證列數、延續與新掛牌檔數、對到標的的列數（`matched_rows`，依推法分的 `matched_rows_by_method`）、新權證依推法與原因的計數、同名回來的檔數（`returned`）、記到另一個標的的列數（`moved_rows`）、沒給值的格數（`missing_values`）、上市名稱筆數（`twse_names`）、末 2 字不是已知發行商的新權證（`unknown_issuers`）。休市日（表是空的）也是 `success`、0 列。依日期順序讀、一天一個 commit：一份 raw 讀不到、不是它的 SHA-256、版面或日期不符時那天記 `failed`、不寫，**停在那天**（後面的權證要接前一天，不能跳過），`partial`、exit 2；重跑從那天接續，已成功的日子不重讀，所以重跑寫入 0 列。
- **輸出**：一個 JSON。`captures`、`done_before`、`success`、`failed` 與 `failed_days`、`stopped`、`not_read_after_stop`、`warrant_days`、`days_without_warrants`、`days_without_twse_names`、`days_with_few_twse_names`（上市名稱少於 500 筆的天數）、`returned`、`moved_rows`、`missing_values`、`warrant_rows`（各天權證列合計）、`matched_rows`、`new_warrants`、`new_listings`、`listed_before`、`new_by_method`、`new_by_reason`、`unknown_issuers`（依末 2 字，多的在前，最多 20 個）、`inserted`、`replaced`（`--reapply` 刪掉的列與標成重讀的天數；沒有要換的是 null）、`requests`、`issue_raw_payload_id`、`issue_sha256`、`captures_read`（`dailyQuotes` 從本 volume／`--fallback-raw-dir` 讀的份數）、`twse_captures_read`、`duration_seconds`。stderr 每 100 份印一行進度。

**研究 DB 的回補**（約 2,730 份 raw，其中約 550 份在正式 volume；2026-12-10 以唯讀掃描全部讀過一次約 6 分鐘，版面 3 種、都讀得懂；寫入約 10 萬列 `warrants`、約 40 萬列 `warrant_underlying_daily`；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1443 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 不在台北 21:15～23:30 起跑（tpex_warrant_issue 那 1 個請求在那段時間與偶數整點前後 10 分鐘會等）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run -d --name research-1443-warrants "${R[@]}" -v stock-lab_stock-data:/prod:ro "$IMG" \
  sh -c 'python -B -m worker.cli warrants backfill --fallback-raw-dir /prod/raw > /data/logs/warrants.json 2> /data/logs/warrants.err; echo $? > /data/logs/warrants.exit'
```

**換規則版本重算**（v1 → v2，#1480）：DB 有別的 `rule_version` 寫的 `warrants`、`warrant_underlying_daily` 列時，不加 `--reapply` 就 `refused`。加了就在一個 commit 裡刪掉那些列、把 `tpex_warrants_day` 的每天標成 `replaced`，再從 2016-07-01 依序重讀（`tpex_warrant_issue` 讀已存的那份，0 個請求）；輸出的 `replaced` 記刪掉的列數（依表與版本）與標成重讀的天數。中途停了就照常重跑（舊列已刪，從沒成功的那天接續）；全部跑完再跑一次 `replaced` 是 null、`inserted` 0。DB 同時有現行版本與別的版本的列（例如 v2 跑到一半，又被沒有版本檢查的舊 image 接續）時不換、`refused`，訊息寫兩版的列數。刪了之後才被拒絕（`tpex_warrant_issue` 讀不到、2016-07-01 前那份 raw 讀不懂）時，`refused` 的輸出也帶 `replaced`。容器名稱與上面相同，命令加 `--reapply`。

**研究 DB 的實跑**：
- **v1**（#1443，2026-12-11）：寫了 `warrants` 129,553 列、`warrant_underlying_daily` 515,769 列，約 691 檔標的對錯（見上面的沿革）。
- **v2 的 `--reapply`**（#1480，2026-12-11，image `d37b87ca`，[回報 7607878626](https://github.com/YiCheng0608/stock-lab/issues/1480#issuecomment-7607878626)）：
  - **實跑**：21 分 43 秒，0 個請求，2,707 天都成功。刪了 v1 的 `warrants` 129,553 列、`warrant_underlying_daily` 515,769 列，寫回 129,553 列、522,707 列。重跑 17 秒，`replaced` null、`inserted` 0。
  - **推法與沒對到的原因**：`name_equal` 121,957、`name_prefix` 3,843、`issue_name` 265；`no_name_match` 由 1,374 減為 425，`ambiguous_name` 137（都是同名的上市、上櫃「凱美」，和 v1 同），`unknown_issuers` 空。
  - **和 v1 比**：
    - v1 對錯的 7 個簡稱 691 檔全部改對；
    - v1 空白的 953 檔新對上；
    - 上市標的由 282 檔降為 8 檔，就是 v1 真的對上的凌陽×5、牧德×3；
    - v1 的 `大億科`×3、`泰博科`×1（instruments 只有較短的「大億」「泰博」）改成空白。
  - **還對不到的 425 檔**：多是標的不是個股（`櫃200`、`國債20`、債券與 ESG 指數等）。應有個股而對不到的：
    - 簡稱帶星號、名稱的星號在後面（`綠界*` 77 檔，對「綠界科技*」）；
    - 簡稱是名稱中段（`藏壽司` 61 檔，對「亞洲藏壽司」）；
    - instruments 沒有以它開頭的名稱（`冠科`、`台銘板`、`宏大` 等）。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 依年：當年掛著的權證檔數、對到標的的比例、標的檔數、之後下市或轉板的標的數
with y(year) as (select distinct strftime('%Y', run_date) from ingestion_runs
                 where run_type = 'tpex_warrants_day')
select y.year, count(*) warrants, round(avg(w.instrument_id is not null), 3) matched,
       count(distinct w.instrument_id) underlyings,
       count(distinct case when i.status <> 'active' then w.instrument_id end) not_active
from y join warrants w on strftime('%Y', w.first_date) <= y.year and strftime('%Y', w.last_date) >= y.year
left join instruments i on i.id = w.instrument_id
group by 1 order by 1;
-- 某天的權證列數與對到比例（#1428 的抽樣日）
select run_date, json_extract(sl_json(metadata_json), '$.warrant_rows') rows_,
       json_extract(sl_json(metadata_json), '$.matched_rows_by_method.name_prefix') by_name,
       json_extract(sl_json(metadata_json), '$.matched_rows') with_issue_table
from ingestion_runs where run_type = 'tpex_warrants_day'
  and run_date in ('2016-07-15', '2017-01-16', '2023-01-16', '2024-07-15');
-- 依推法、原因
select match_method, unmatched_reason, count(*) from warrants group by 1, 2;
-- 新格式權證依標的交易所的對上比例（上市名稱是今天的，比例會比上櫃低）
select coalesce(i.exchange, '(none)') exchange, count(*) from warrants w
left join instruments i on i.id = w.instrument_id
where w.unmatched_reason is not 'old_name_format' group by 1;
-- 同代號同名卻分成兩列（應為 0 列：同名回來是延續）
select symbol, name, count(*) from warrants group by 1, 2 having count(*) > 1;
-- 沒完成的日子
select request_key, status, error from ingestion_runs
where run_type = 'tpex_warrants_day' and status <> 'success';
```

## 公司治理評鑑（#1447）

研究 DB 的 `governance_evaluations`（證交所公司治理中心 `cgc.twse.com.tw` 歷屆結果 PDF，第 1 屆受評年 2014 起；一屆、一家、一個分組一列），讓 G1（治理評鑑級距高的先買，Gompers, Ishii & Metrick 2003）登記得了。來源、端點、版面、各屆公布範圍與日期、條款與使用條件見 [DATA_SOURCES「公司治理評鑑」](../DATA_SOURCES.md#公司治理評鑑)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫屆別、代號與計數。**正式 DB 只有 0070 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.governance_evaluations`](../../backend/worker/governance_evaluations.py)（[CLI](CLI.md#現有-worker-cli)）`governance-evaluations backfill [--first-edition N] [--last-edition M] [--reapply] [--max-requests N]`。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **問什麼**：最新頁（不帶參數的 `listCh`）每次都問；它沒列、還沒寫入的屆才問該受評年的年份頁（年份頁成功過就重讀已存的 raw，不再問）。每屆一個 PDF：已寫入、且頁面連的還是同一個檔（`/static/…` 路徑相同）就不再抓；連結換了才重抓，內容相同時寫入 0 列（只更新路徑日與它推出的日期）。`--first-edition`／`--last-edition` 限屆別，未指定為第 1 屆到最新頁的最新一屆。
- **請求**：間隔至少 3.5 秒、每個只試一次（不重試）；台北 21:15～23:30 與偶數整點前後 10 分鐘等待；連續 3 個請求失敗就停。首次約 23 個請求、約 2 分鐘；之後每次 1 個。
- **每列**：`edition`、`eval_year`、`group_name`（`market` 是上市／上櫃名單；分組是 `financial`、`cap100_electronics`、`cap100_non_electronics`、`cap50_100`、`cap_under50`）、`market`（`sii`／`otc`；分組列取該代號在上市／上櫃名單的市場，兩邊都沒有是 NULL）、`symbol` 與 `name_in_source`、`status`（`rated` 有級距 `(pct_from, pct_to]`，前 5% 是 0～5、6%至20% 是 5～20；`excluded` 是不列入受評、沒有級距）、`published_to_pct`（該屆該組公布到哪：第 1 屆 20、第 2 屆 50、之後 100）、`cover_date`（PDF 封面）、`path_date`（連結的 `/static/<日期>/`）、`data_as_of`（兩者較晚的）、`available_date`、`source=cgc_governance_evaluation`、`raw_payload_id`。
- **可得日**（#1430 [決定 7572806451](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572806451)第 4 點）：`data_as_of` **之後**的第一個上市交易日（研究 DB 的上市日 K）；研究只用 `available_date` 當天起的級距。30 天內找不到交易日的屆記 `failed`、不寫。
- **代號對 `instruments`**：受評年 1 月 1 日到 `available_date` 之間有日 K 的同代號標的，先找列的市場（上市 `TWSE`、上櫃 `TPEx`），找不到再找另一個市場；都沒有則 `instrument_id` 留空，列在 `unmatched_codes`。
- **家數核對**：每個級距讀出的家數對 PDF 標題（第 1、2 屆對「以下名單計…」），不等的列在該屆 manifest 與輸出的 `mismatches`（屆、組、市場、級距、標題的數、讀出的數），不擋寫入。標題、日期、名單的行讀不懂、同一名單代號重複、PDF 不是該屆的，整屆不寫、記 `failed`，下次重抓。
- **manifest**：每個頁面、每屆一列 `ingestion_runs`（`run_type=governance_evaluations`、`request_key=governance_evaluations:list:<受評年|latest>`／`governance_evaluations:edition:<屆>`）；屆的 `metadata_json` 記 `raw_payload_id`、`path`、`eval_year`、`pdf_sha256`（PDF 本身的；`raw_payloads.sha256` 是 JSON 包裝的）、`mismatches`、寫入計數、公布範圍與日期。年份頁的 `run_date` 是該受評年的 1 月 1 日，最新頁的是第一次問的那天（raw 的 `data_as_of` 空白）。raw 是回應位元組的 JSON 包裝（含 sha256，`source=cgc`）。
- **輸出**：一個 JSON。`requests`、`lists_requested`／`lists_reread`／`lists_failed`、`done_before`、`requested`、`reapplied`、`success`、`failed` 與 `failed_editions`、`not_listed`、`editions`（每屆的列數、受評、不列入、分組列、公布範圍、可得日、寫入計數）、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`unmatched` 與 `unmatched_codes`、`mismatches`、`aborted`、`waited_seconds`、`duration_seconds`。`--reapply` 不送請求，改讀已寫入各屆的 raw 重寫（沒有差異時 `changed` 0）。

**研究 DB 的回補**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1447 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 要連網（cgc.twse.com.tw）；不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run --rm --name research-1447-governance "${R[@]}" "$IMG" \
  python -B -m worker.cli governance-evaluations backfill > governance.json
# 冪等：第二次跑只問最新頁 1 個請求，寫入 0 列
```

**研究 DB 的實跑**（2026-12-11，master `d37b87ca`；[回報 7606193923](https://github.com/YiCheng0608/stock-lab/issues/1447#issuecomment-7606193923)）：第 1～12 屆全部寫入，27,354 列（評級 17,375、不列入受評 1,615、分組 8,364），各屆、各市場、各級距的家數都等於 PDF 標題；24 個代號對不到 `instruments`。23 個請求，第二次跑 1 個請求、寫入 0。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 各屆、各市場、各級距的家數與之後下市的家數（AC-1、AC-2）。「之後下市」同 #1430：
-- 代號在 instruments 沒有 active 列（上櫃轉上市的公司有上市 active 列，不算）
select g.edition, g.market, g.status, g.pct_from, g.pct_to, count(*) n,
       sum(g.instrument_id is null) unmatched,
       sum(not exists (select 1 from instruments i2
                       where i2.symbol = g.symbol and i2.status = 'active')) delisted_later
from governance_evaluations g
where g.group_name = 'market' group by 1, 2, 3, 4, 5 order by 1, 2, 3, 4;
-- 各屆的日期與公布範圍
select edition, min(cover_date), min(path_date), min(available_date), max(published_to_pct)
from governance_evaluations group by 1 order by 1;
-- 沒完成的頁面與屆、家數不符的級距
select request_key, status, error, json_extract(sl_json(metadata_json), '$.mismatches')
from ingestion_runs where run_type = 'governance_evaluations'
  and (status <> 'success' or json_array_length(json_extract(sl_json(metadata_json), '$.mismatches')) > 0);
```

## 產業關聯表（#1453）

研究 DB 的 `io_flows`（一格一列）與 `io_sectors`（各表的列、欄代碼與名稱），來源是主計總處的產業關聯表：年表 2006～2024（105、110 年沒有）與 100、105、110 年基本表，給 CS2（上下游產業的報酬領先本產業，Menzly & Ozbas 2010）用。來源、端點、條款、robots.txt 與使用條件見 [DATA_SOURCES「產業關聯表」](../DATA_SOURCES.md#產業關聯表)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫年度、表別、部門代碼與計數。**正式 DB 只有 0072 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.io_tables`](../../backend/worker/io_tables.py)（[CLI](CLI.md#現有-worker-cli)）`io-tables backfill [--first-year Y] [--last-year Y] [--reapply] [--max-requests N]`。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **問什麼**：年表頁每次問一次，取每個 `<li>`（年度）裡 ODF 連結前一個連結的文字當表別（`購買者價格使用表`→`use_purchaser`、`購買者交易表`→`transactions_purchaser`、`供給表`→`supply`），認不得的列在 `unknown_links`（run `partial`）；年度只連到別頁的（105、110）列在 `years_elsewhere`。基本表是 `BASIC_FILES` 的 14 個 XML（主計總處 XML 網址索引裡的固定網址，不經 `Create=1` 頁），年表頁失敗時照樣問。只問 `ws.dgbas.gov.tw`、`www.stat.gov.tw` 的 https 網址，含 `Create=1` 等 robots.txt 擋的網址一律不問（`refused_url`；年表頁上這種 ODF 連結列在 `unknown_links`，基本表清單裡的該表失敗）；相對網址以年表頁補全。已寫入、網址相同的表不再抓；網址換了才重抓，檔案 sha256 和已寫入的相同時只記新網址、寫入 0 列。`--first-year`／`--last-year` 限西元年度。
- **請求**：間隔至少 3.5 秒、每個只試一次（不重試）；台北 21:15～23:30 與偶數整點前後 10 分鐘等待；連續 3 個請求失敗就停。首次約 39 個請求；之後每次 1 個。
- **表別**：年表 `edition=annual`，`table_kind` 是上面三種；基本表 `edition=basic`，`table_kind` 是 `transactions_purchaser_<部門數>`（產品對產品）、`supply_<部門數>`、`use_purchaser_<部門數>`（產品對產業），部門數照原表（52、63、163、164、166）。
- **每列**（`io_flows`）：`edition`、`year`（西元）、`table_kind`、`row_code`、`col_code`、`value`、`unit`、`data_as_of`、`available_basis`、`available_date`、`source=dgbas_io_table`、`raw_payload_id`、`collected_at`。代碼照原表、含合計、最終需要與原始投入，不跨表對照：95～104 年的列是 52 個產品（`01`～`52`），106 年起是 63 個產品（`01`～`63`，依序對應產業 `AA`～`SC`），欄都是 63 個產業；基本表的代碼是 XML 的（範圍用 `~`，例如 `01~63`）。空白格沒有列；資料區的文字格列在 manifest 的 `text_cells`，不寫成 0。`unit` 是表上的「單位：」；XML 沒寫單位，記成 `新台幣百萬元`（報告與年表的單位，試跑時與鄰近年表核對過量級），是推定的：基本表的 manifest 記 `unit_inferred: true`。數值不是有限數（`NaN`、`inf`）時該表失敗、不寫。
- **代碼**（`io_sectors`）：每表每軸（`row`／`column`）一列：`code`、`name`、`position`（原表順序，1 起）、`is_total`（範圍代碼 `A-B`、`A~B`、`X=A-B`、`A-B=C-D`）。`P4-(1)` 這類是 P4 的細項，不是範圍、也不算進合計。
- **可得日**（#1450 [決定 7580581816](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580581816)第 6 項）：`available_date` 是 `data_as_of` **之後**的第一個上市交易日（研究 DB 的上市日 K，日 K 之後改查已存的官方行事曆）；還沒有那天的交易日時留空、列在 `pending_available`，之後的執行（不送請求，重讀已存的 raw）補上。研究只用 `available_date` 當天起的表。
  - 基本表：`data_as_of` 是報告封面月份的月底（100 年 2015-01-31、105 年 2020-01-31、110 年 2025-01-31，`BASIC_COVERS`），`available_basis=report_cover`。
  - 年表：發布行事曆查不到。檔案的 `Last-Modified`（台北日期）不晚於「年度＋2 年的 12-31」時當 `data_as_of`、`available_basis=file_date`；沒有或較晚時用該 12-31、`available_basis=conservative`，manifest 照記 `file_date`。較晚的**推定**是重新上架（95～99 年 5 個 ods 都在 2015-04-20 同一小時內，106、107 年供給表是同一個 2021-01-12 08:53:22），但分不出是不是首次發布；登記用這張表的研究輪時寫明用哪個日期，可拿 `file_date` 當較嚴的敏感度檢查。
  - 年表的下限：年表要等它的編製基礎（年表頁「以 N 年基本表為編製基礎」，manifest 的 `base_year`）發布才編得出來，上面得到的日期早於那版基本表報告封面月份的月底時，改用該月底、`available_basis=base_report_cover`。95 年基本表不回補，但封面月份（「中華民國 99 年 1 月編印」，2010-01）在 `BASIC_COVERS` 裡，限 2006～2010 的年表。沒有 `base_year` 或它不在 `BASIC_COVERS` 時該表失敗、不寫。
  - 改版：已寫入的表抓到 sha256 不同的新檔時，`data_as_of` 不早於抓取日（台北），較晚時 `available_basis=revised`，manifest 記 `revised_on`，`--reapply` 沿用，新值不會回填到舊日期。
  - 試跑（2026-12-10）各表的依據：基本表全是 `report_cover`；年表 2006、2007、2011、2012、2017（兩表）、2022（兩表）是 `base_report_cover`，2013～2015、2018 使用表、2019（兩表）是 `file_date`，其餘 `conservative`（2024 兩表的 `available_date` 待補）。
- **合計核對**：每個範圍代碼逐格比它範圍內各項的和（範圍裡的合計只算它的組成，範圍外的合計當一項；`S1=AA-SC` 的 `S1` 可當範圍端點），兩軸都比。不等的格數記在 `totals.mismatches`，差超過「項數 × 0.5」（原表各項四捨五入能造成的）另計 `beyond_rounding`，前 200 格列在 `totals.listed`（軸、合計代碼、哪一格、表上的值、加總、項數），不改值；合計格空白（原始投入列在最終需要欄）記 `blank_totals`，不算差。
- **manifest**：年表頁一天一列（`io_tables:annual-page:<日期>`），每表一列（`io_tables:<edition>:<year>:<table_kind>`）；表的 `metadata_json` 記 `raw_payload_id`、`url`、`label`、`base_year`（年表的編製基礎年）、`file_sha256`（檔案本身的；`raw_payloads.sha256` 是 JSON 包裝的）、`last_modified`、`totals`、`rows`、`columns`、`cells`、`blank_cells`、`text_cells`、`skipped_rows`（沒有數字的列，例如附註）、日期與寫入計數。raw 是回應位元組的 JSON 包裝（含 sha256 與 `Last-Modified`，`source=dgbas`）。
- **輸出**：一個 JSON。`requests`、`page_failed`、`years_elsewhere`、`years_without_table`、`unknown_links`、`done_before`、`requested`、`same_file`、`reapplied`、`success`、`failed` 與 `failed_tables`、`tables`（每表的列欄數、格數、可得日與依據、寫入計數、合計不符數）、`pending_available`、`cells`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`total_mismatches`、`beyond_rounding`、`aborted`、`waited_seconds`、`duration_seconds`。`--reapply` 不送請求，改讀已寫入各表的 raw 重寫（沒有差異時 `changed` 0）。換了檔案的表，所有列的 `raw_payload_id` 都指到新檔，算 `updated`。

**產業碼對部門的對照表**：[`tools/research/io_sector_map.json`](../../tools/research/io_sector_map.json)（研究設定，和 `bar_exclusions.json` 同一處），由統籌 review。

- 對象是 63 個產業部門（`io_flows` 的欄代碼 `AA`～`SC`）：年表 2006～2024 的全部表，以及基本表 2016、2021 的 `supply_63`、`use_purchaser_63`（試跑核對過欄都依序有這 63 個）。產品對產品表（`transactions_purchaser_*`）與細部門基本表用產品代碼，不在本版；列代碼（產品）也不在表裡。部門代碼跨期一致，但名稱與定義隨當年的行業分類略有不同：95～104 年表有 27 個部門名稱和對照表（113 年表）不同（例如 CL、CW、O、SA），106 年表有 2 個（CJ、HE）。
- 涵蓋 [INDUSTRY_CLASSIFICATION](../INDUSTRY_CLASSIFICATION.md) 的全部一般產業碼（研究 DB 成員表的代碼加 19 綜合）：對得到的在 `codes`（每個代碼的部門、權重與理由），成員雜、對不到少數部門的在 `unmapped`（19 綜合、20 其他、33 農業科技、35 綠能環保、37 運動休閒、38 居家生活，各附理由，不猜）；07、13、80、91 不是產業（`not_industries`）。
- 一個代碼落在幾個部門時權重均分（沒有成員營收的拆分可用，不另猜比例），權重和為 1；`worker.io_tables.load_sector_map` 讀取時檢查部門存在、權重為正、和為 1、每項有理由，`test_io_tables` 另查涵蓋。
- 電子產業碼 24～31 在 63 部門裡只落在 `CR`（24、28，26、31 的一半）與 `CS`（25、27，26、31 的一半），29 在 `GA`、30 在 `JC`：同部門的代碼在年表上分不開，上下游訊號相同（`electronics_note`）。

**研究 DB 的回補**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1453 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 要連網（www.stat.gov.tw、ws.dgbas.gov.tw）；不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run --rm --name research-1453-io "${R[@]}" "$IMG" \
  python -B -m worker.cli io-tables backfill > io_tables.json
# 冪等：第二次跑只問年表頁 1 個請求，寫入 0 列
```

**研究 DB 的實跑**（台北 2026-12-11 09:22～09:26，master `d37b87ca`；[回報 7606481813](https://github.com/YiCheng0608/stock-lab/issues/1453#issuecomment-7606481813)、[核對 7606717862](https://github.com/YiCheng0608/stock-lab/issues/1453#issuecomment-7606717862)）：38 表都是 `success`，寫入 354,052 格與 6,704 個部門列；合計不符只在 2022～2024 年表的供給表（各 62 格，`S1-SD` 不含 SD）與 2022 年表的使用表（2 格，四捨五入內）。39 個請求（`www.stat.gov.tw` 1、`ws.dgbas.gov.tw` 38），第二次跑 1 個請求、寫入 0。2024 兩表的可得日是 2027-01-04（研究 DB 有 2027 年的官方行事曆）。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 各表的格數、列欄數、可得日與依據（AC-1、AC-2）
select f.edition, f.year, f.table_kind, count(*) cells,
       count(distinct f.row_code) row_codes, count(distinct f.col_code) col_codes,
       min(f.data_as_of), min(f.available_date), min(f.available_basis)
from io_flows f group by 1, 2, 3 order by 1, 2, 3;
-- 合計不符、文字格與沒完成的表
select request_key, status, error, json_extract(sl_json(metadata_json), '$.totals.mismatches'),
       json_extract(sl_json(metadata_json), '$.totals.beyond_rounding'),
       json_array_length(json_extract(sl_json(metadata_json), '$.text_cells'))
from ingestion_runs where run_type = 'io_tables' and request_key not like '%annual-page%';
```

## 職類別薪資調查（#1487）

研究 DB 的 `occupation_employment`（一年、一個中行業、一個職類一列），來源是勞動部的職類別薪資調查：民國 99～114 年（2010～2025 年 7 月）的表 1 與表 4～20，給 OC1（產業的勞動流動性，Donangelo 2014）用。來源、端點、授權、robots.txt 與使用條件見 [DATA_SOURCES「職類別薪資調查」](../DATA_SOURCES.md#職類別薪資調查)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫年度、表別、行業與職類代碼與計數。**正式 DB 只有 0076 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.occupation_survey`](../../backend/worker/occupation_survey.py)（[CLI](CLI.md#現有-worker-cli)）`occupation-survey backfill [--first-year Y] [--last-year Y] [--reapply] [--max-requests N]`，年是民國年。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **問什麼**：每年的檔是固定網址（`YEAR_FILES`）：一表一檔的年問表 1、表 4～20 共 18 個，PDF 的年問整本報告 1 個。只問 `statdb.mol.gov.tw` `/html/` 下的 https 網址（`refused_url`），不跟轉址。回應開頭不是 xls／xlsx／PDF 的（錯誤頁）不存、該年失敗，下次再問。
- **請求**：間隔至少 3.7 秒、每個只試一次（不重試）；台北 21:15～23:30 與偶數整點前後 10 分鐘等待；連續 3 個請求失敗就停。首次 203 個請求；之後 0 個（已存且網址相同的檔不重抓）。
- **讀檔**：xls 用 `olefile` 讀 BIFF8 記錄（SST、LABELSST、NUMBER、RK、MULRK、公式的快取值），xlsx 用標準函式庫，PDF 用 `pypdf` 依位置抽字：113、114 年的報告每頁放兩份、各裁一半（`re W n`），裁切範圍外的字不算；同位置重畫兩次的粗體字只留一次；一字一段的表依字距接回。報告從「統計表」那頁之後才算統計表（前面的分析也有小的「表 N」）。右頁沒有職類名稱的，照左頁的列順序。
- **每列**：`survey_year`（民國）、`data_month`（`YYYY-07`）、`table_no`、`industry_rev`（行業標準分類第幾次修訂）、`industry_level`（`major` 是該表大行業自己的總計欄，`group` 是中行業）、`industry_code`、`industry_name`（當年表上的名稱）、`occupation_rev`、`occupation_level`（`total`／`major`／`detail`）、`occupation_major`（所屬大職類）、`occupation_code`（來源沒有職類代碼，空）、`occupation_name`、`position`（表上的順序）、`employees`、`total_wage`、`regular_wage`、`irregular_wage`、`annual_wage`、`annual_wage_period`、`value_status`、`cell_status`、`full_time_only`、`basis_note`、`available_date`、`available_rule`、`source=mol_occupational_wage_survey`、`raw_payload_id`、`collected_at`。唯一鍵是（年、行業代碼、大職類、職類名稱）。
  - **行業代碼**：大行業是字母（`C`），中行業是當年的中類代碼（`26`）、幾個中類合成一組的範圍（`45-46`、`09-10`）、或調查自己把一個中類分開的一塊（中類加字母，`50a` 海洋水運業、`56a` 餐館、`35a`／`35b` 電力、氣體燃料）；零售業在另列綜合商品零售業的年是 `47-48ex47a`，其他專業、科學及技術服務業在另列研究發展服務業的年是 `75-76`、否則 `72+75-76`。名稱對代碼寫死在 `GROUP_CODES`／`SPLIT_CODES`，認不得的名稱該年失敗。代碼與職類都**不跨年對照**：同一代碼在不同修訂的範圍可能不同，細職類名稱 99 年（第 5 次）和 100 年起（第 6 次）不同。
  - **薪資**：99～110 年是 7 月的平均每人月薪資（元）：總薪資、經常性薪資、非經常性薪資。111 年起是經常性薪資（元）與 `annual_wage`（表上萬元 × 10,000 存成元）：111 年是 110-08～111-07 的總薪資，112 年起是前一曆年的薪資所得（`annual_wage_period` 記期間）。
  - **缺值**：沒有數字的格存空值，`cell_status` 記每格的狀態：`unknown`（數字不詳：99～108 年 `…`、112 年起 `---`）、`none`（無數字：99～108 年 `—`、112 年起 `-`）、`unknown_or_none`（109～111 年只有一個符號，分不出），`value_status` 是一列各格一致時的狀態，不一致是 `mixed`。不補零。
- **斷點**（行業分類以各年表上的中行業名稱判斷，107 年報告寫明改用第 10 次）：

| 資料年 | `industry_rev` | `occupation_rev` | `full_time_only` | 其他 |
| --- | --- | --- | --- | --- |
| 99 | 8 | 5 | 否 | |
| 100～101 | 8 | 6 | 否 | |
| 102～106 | 9 | 6 | 否 | 104、105 年第一個大職類叫「主管及經理人員」：照表上的名稱存，核對時當同一大職類 |
| 107～110 | 10 | 6 | 否 | |
| 111 | 10 | 6 | **是** | 表 4～20 沒有總計列；薪資欄改變 |
| 112～114 | 11 | 6 | 是 | 人數依新基準校正（`basis_note`），報告寫「與歷年發布資料不宜進行比較」 |

- **可得日**：`available_date` 是資料年 Y 的次年 6 月最後一個上市交易日（收盤後才可用，`available_rule=after_close_last_june_session`）：研究 DB 有 7 月以後的上市日 K 時取 6 月最後一個有日 K 的日子，否則查已存的官方行事曆（沒有休市列的平日算交易日）；都還不知道時留空、列在 `pending_available`，之後的執行（不送請求，重讀已存的 raw）補上。研究只用 `available_date` 收盤後的資料。
- **和表 1 核對**（AC-1）：表 4～20 每個中行業（與大行業的總計欄）的總計列（99～110 年）與 7 個大職類的受僱員工人數，逐格和表 1 同一行業的格比，數字與狀態都要相同；不同的格記在年度 manifest 的 `table1.mismatches`，前 200 格列在 `table1.listed`（表、行業、職類、表上的值與狀態、表 1 的值與狀態），不改值。檔裡沒有的列（見下）狀態是 `missing`。111 年起沒有總計列，大職類的和與表 1 總計另比（`total_vs_majors`，表 1 不陳示的格不算進和，所以會不等）。
- **檔裡缺的列**：PDF 的字有時不在文字層（畫成外框或整頁是圖）。一張表缺某個大職類列時，它底下的細職類會被算到前一個大職類，所以改用同一年其他表的「細職類 → 大職類」；只有這張表有的細職類，前後已知的列屬同一大職類才照它，跨到缺的大職類就該年失敗。缺的列記在 `repair.lacking`，照前後判斷的記在 `repair.inferred`，沒有字的頁數記在 `blank_pages`。
- **少了細職類列**（`details`）：PDF 的一列不在文字層、或讀到的值數不等於該頁的欄數時，那一列在該表的每個中行業都不在，上面的檢查看不出來。所以另外列出：
  - `sum_mismatches`／`sum_mismatches_listed`：大職類底下的細職類人數**全部有值**時，加總不等於大職類的（表、行業與代碼、大職類、大職類的值、加總、細職類數）。有一格不詳或無就不比，所以多半是大行業總計那一欄抓得到（少一列時每一欄都少）。
  - `absent_blocks`：缺了大職類列、底下也沒有任何細職類的表（整塊不在檔裡）。
  - 只列出、不改值；用到這些表的研究要知道那個行業的職類組成不完整。
- **manifest**：每檔一列（`occupation_survey:<民國年>:<t01～t20 或 report>`）記 `raw_payload_id`、`url`、`file_sha256`（檔案本身的；`raw_payloads.sha256` 是 JSON 包裝的）、`bytes`；每年一列（`occupation_survey:<民國年>:year`）記 `urls`、`raw_payload_ids`、兩種修訂、各表的中行業數、`cells`（有值／不詳／無／分不出的格數，AC-2）、`table1`、`details`、`repair`、`blank_pages`、可得日與寫入計數。raw 是回應位元組的 JSON 包裝（`source=mol`，`app.raw_paths` 的 `.gz`）。
- **輸出**：一個 JSON。`requests`、`requested_files`、`stored_files_reused`、`done_before`、`reapplied`、`success`、`failed` 與 `failed_years`、`years`（每年的列數、格數、核對數與不符數、缺的列、空白頁、可得日、寫入計數）、`pending_available`、`cells`、`rows`、`inserted`／`updated`／`removed`／`unchanged`／`changed`、`table1_mismatches`、`aborted`、`waited_seconds`、`duration_seconds`。已完成且有可得日的年不重寫（`done_before`）；`--reapply` 改讀已存的 raw 重寫已完成的年（0 個請求，沒有差異時 `changed` 0）。

**限制**（OC1 登記時要處理）：
- **一個中行業一個值**：同一個中行業的公司值相同，全市場約 35 個不同的值（對照表用到的中行業：第 8、9 次 36 個，第 10、11 次 35 個）；電子業 24～31 約四成只落在 26、27 兩個中行業。排序選「前 N 名」時的同值、五分位退化怎麼處理，**由登記那一輪寫死**，不在這裡定。
- **111 年（只算全時）與 112 年（新基準）兩個斷點**：111 年起人數只含全時受僱員工、112 年起依新基準校正，跨這兩年的變化有一部分是口徑造成的。OC1 那一輪要列出這兩個斷點，並寫明可能往哪個方向偏（例如部分工時比重高的行業 111 年起人數變少，用人數算的指標會偏向全時工作多的行業）。
- 109～111 年的空值分不出是不詳還是無；職類不跨年對照，要跨年比的指標只能用大職類或自己定對照。
- 表上的總計與大職類是調查本身的推估，和表 1 不同的格照原值存（見核對）。

**產業碼對中行業的對照表**：[`tools/research/occupation_industry_map.json`](../../tools/research/occupation_industry_map.json)（研究設定，和 `io_sector_map.json` 同一處），由統籌 review。

- 每次行業分類修訂一份（`revisions` 的 `8`～`11`，各列適用的年與該修訂的中行業代碼與名稱）：`occupation_employment` 的列依 `industry_rev` 選一份，對 `industry_level=group` 的 `industry_code`。
- 涵蓋 [INDUSTRY_CLASSIFICATION](../INDUSTRY_CLASSIFICATION.md) 的全部一般產業碼（研究 DB 成員表的代碼加 19 綜合）：對得到的在各修訂的 `codes`（中行業、權重與理由），每份修訂對到的代碼相同；`unmapped` 是 19 綜合、20 其他、33 農業科技、35 綠能環保、37 運動休閒、38 居家生活（各附理由，不猜）；07、13、80、91 不是產業（`not_industries`）。
- 一個代碼落在幾個中行業時權重均分（沒有成員營收的拆分可用），權重和為 1；`worker.occupation_survey.load_industry_map` 讀取時檢查中行業在該修訂裡、權重為正、和為 1、每項有理由、四份修訂涵蓋 99～114 年且對到的代碼相同，`test_occupation_survey` 另查涵蓋。
- 寫死的處理：電子業 24、28 → `26`，25、27 → `27`，26、31 各半，29 電子通路 → `45-46` 批發業，30 資訊服務 → `62`、`63` 各半（`electronics_note`）；14 建材營造 → `41` 建築工程業與 `67` 不動產開發業各半；22 生技醫療 → `20` 藥品與 `33` 其他製造業（醫療器材）各半；18 貿易百貨 → `45-46` 與零售（第 8、9 次是 `47a` 綜合商品零售業，第 10 次起 `47-48`）各半；20、33、35、37、38 不對（`unmapped`），91 存託憑證不是產業。
- **下市股的產業碼**：研究 DB `instruments.industry` 對下市股是空的，用[官方產業的逐月成員表](#官方產業的逐月成員表)（T 日用 `snapshot_date ≤ T` 的最新一份；上市的分類是回溯的）。

**研究 DB 的回補**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1487 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 要連網（statdb.mol.gov.tw）；不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run --rm --name research-1487-occupation "${R[@]}" "$IMG" \
  python -B -m worker.cli occupation-survey backfill > occupation_survey.json
# 冪等：第二次跑 0 個請求，寫入 0 列
```

**試跑**（2026-12-11，暫存 DB，真實檔案；[#1487 回報 7607799451](https://github.com/YiCheng0608/stock-lab/issues/1487#issuecomment-7607799451)）：99～114 年 16 年全部成功，203,889 列、203 個檔（raw 83 MB）。
- 和表 1 核對：每年 784～896 格，不符合計 142 格，幾乎都是表 4～20 印 `…`（不詳）而表 1 有數字（來源本身如此，照原值存）；109 年 1 格相反。113 年的 PDF 有三處不在文字層（20 格記 `missing`）：
  - 表 10「事務支援人員」的大職類列：它的細職類依同一年其他表歸回（`repair`）。
  - 表 10「基層技術工及勞力工」：每個中行業都少 1 個細職類列（「收票員、引座員、休閒遊樂場所服務員」，112、114 年都有）。`details` 只在大行業總計那一欄比得到（其他欄有不詳的格），列 1 格。
  - 表 20「基層技術工及勞力工」：最後一頁是圖，大職類列與細職類列整塊不在（`absent_blocks`）；同一頁的「事務支援人員」大職類列也不在，它的細職類歸回。
  - 其他 15 年 `details` 都是 0 格、沒有缺塊。用到 113 年職類組成的研究要知道 H（運輸及倉儲業）、S（其他服務業）兩個行業不完整。
- 111 年起大職類的和與表 1 總計不等的格（`total_vs_majors`）111 年 47 格、112 年 51、113 年 59、114 年 44，是表 1 不陳示的格沒算進和。
- 第二次跑與 `--reapply`：0 個請求、`changed` 0（暫存 DB 沒有日 K，`available_date` 都待補，所以兩次都重讀 raw 比對；研究 DB 有日 K 時第二次跑是 `done_before`、寫入 0 列）。
- 對照表用到的中行業在各修訂的每一年都有（暫存 DB 核對）。

**研究 DB 的實跑**（台北 2026-12-12 04:56～05:16，image `t1466-backend:31ac51d0`（master `31ac51d0`，含 #1492），研究 DB 在 `0077_user_settings`、沒跑 `init-db`；`--memory 2g`；[回報 7635350763](https://github.com/YiCheng0608/stock-lab/issues/1487#issuecomment-7635350763)）：
- **回補**：16 年全部成功，寫入 203,889 列（格數：有值 337,813、不詳 82,927、無 267,338、分不出 81,166）。203 個請求（都是 `statdb.mol.gov.tw`，沒有失敗），16 分 16 秒，峰值記憶體 503 MiB。203 檔的 `file_sha256` 和試跑逐檔相同。
- **核對**：表 1 不符 142 格、113 年 `details`（表 10 `H` 的 `sum_mismatches` 1 格、表 20 的 `absent_blocks` 1 處）、`total_vs_majors`，都和試跑相同。
- **可得日**：16 年都填上了（研究 DB 有日 K，`pending_available` 空）：99 年 2011-06-30 到 114 年 2026-06-30。
- **冪等**：第二次跑 `done_before` 16、0 個請求、寫入 0 列（5 秒）；`--reapply` 0 個請求、`unchanged` 203,889、`changed` 0（3 分 48 秒，峰值 454 MiB）。
- **AC-3**（研究 DB，唯讀）：對得到中行業的上市櫃普通股，2010-07-01 是 1,149／1,299 家（當天還沒有可用的資料年）、2017-07-03 是 1,478／1,629 家（用 105 年，36 個中行業都有）、2025-07-01 是 1,699／1,900 家（用 113 年，35 個都有）。
- **磁碟**：新表與兩個索引共 98 MB（`dbstat`：表 77.4 MB、唯一鍵 16.0 MB、`available_date` 索引 4.4 MB）；raw 在 `raw/mol/2026/12/11/`，85 MB。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 各年的列數、中行業數與可得日
select survey_year, industry_rev, count(*) rows, count(distinct industry_code) industries,
       min(available_date), max(available_date)
from occupation_employment group by 1, 2 order by 1;
-- 各年的格數（有值／不詳／無／分不出）、表 1 不符、缺的列與失敗
select request_key, status, error, json_extract(sl_json(metadata_json), '$.cells'),
       json_extract(sl_json(metadata_json), '$.table1.mismatches'),
       json_extract(sl_json(metadata_json), '$.repair.lacking'),
       json_extract(sl_json(metadata_json), '$.details.sum_mismatches'),
       json_extract(sl_json(metadata_json), '$.details.absent_blocks')
from ingestion_runs where run_type = 'occupation_survey' and request_key like '%:year';
```

## 專利公報（#1522）

研究 DB 的 `patent_grants`（一期、一件、一位申請人一列，只存申請人有台灣（`TW`）的案），來源是智慧局專利公告公報 2013-01（卷 40 第 1 期）起每期的 `patent.xml`，給 PT1（創新效率：核准專利數 ÷ 研發費用，Hirshleifer, Hsu & Li 2013）用。來源、端點、TLS、欄位與使用條件見 [DATA_SOURCES「專利公報」](../DATA_SOURCES.md#專利公報)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫期別、年度與計數；名稱對照的明細（申請人名稱、代號）放 `<資料目錄>/evidence/1522/`，不貼 Issue、PR。**正式 DB 只有 0078 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**（[`worker.patent_gazette`](../../backend/worker/patent_gazette.py)，[CLI](CLI.md#現有-worker-cli)）：抓取與寫入分開（照 `fundamentals xbrl-fetch`／`xbrl-apply`），約 1～2 天的抓取不占研究 DB 的寫入順位。三個命令都只在研究 DB 的環境跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不送請求）。

- `patent-gazette fetch [--dir DIR] [--first-year Y] [--last-year Y] [--issue 卷期] [--recheck] [--max-requests N]`：**不寫 DB、不持有維護模式**。
  - **問什麼**：`ftps://ftp.tipo.gov.tw`（port 990、隱式 TLS、匿名）。期別：2013～2017（卷 40～44，`/ftp/` 路徑）不列目錄，每卷第 1～36 期（每月 1、11、21 日各一期，`ISSUES_PER_VOLUME`；`/ftp` 放的遠不只公報，2026-12-12 全量第一次跑時 `NLST /ftp` 120 秒沒有回應），輸出的 `enumerated` 是這樣排出的期數，不存在的期 `SIZE` 失敗會列在 `failed`。**限制**：舊路徑的期別是排出來的、不是列出來的，某一卷要是多出第 37 期（例如加刊）就抓不到；全量讀回時舊路徑每年應是 36 期，少於或多於 36 的逐年寫在回報（[決定 7640465852](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7640465852)）。排出來而實際不存在的期，每次重跑都會再問一次、再算一次失敗，已存的期又不讓計數歸零：這種期有 5 期以上時，中斷後續跑會在第 5 期停，後面還沒抓的期抓不到（`test_an_issue_counted_but_missing_is_asked_again_on_each_rerun`）；讀回時有缺期，先在 #1522 回報，不自己改規則；2018 起每年用 `LIST` 列 `/PatentIsuRegSpecXMLB/<民國年>`：這台主機的 `NLST` 不回真正的目錄，只回連結與檔案。2026-12-12 全量時，107～111 底下的期是目錄，`NLST` 回 0 個名稱，那五年一期都沒抓；112 底下是連結，列得到。`LIST` 的目錄行、檔案行取名稱，連結行取 ` -> ` 前的名稱，`.`、`..` 略過；有一行認不出格式，那一年記失敗（`failed` 的 `listing <民國年>`），不會當成空的。今年以前的年份列出 0 期也記失敗、不存進 manifest，下次重跑再列；只有今年可以是 0 期。列過的目錄記在 manifest，之後只重列最新的一年；manifest 裡存成 0 期的過去年份（舊程式的 `NLST` 留下的）會重列（[決定 7649909690](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7649909690)）。每期送 `SIZE`、`MDTM`、`RETR` 三個請求（`--issue` 指定的期不列目錄）。
  - **完整性**：收到的位元組數等於 `SIZE` 才算完整；伺服器傳完完整的檔有時回 `426`，回應碼照記、不當依據（[決定 7631951729](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7631951729)）。大小不符、XML 解析不了、件數不等於 `total-count`、有別期的案，或同一證書號兩筆、而且解析出的欄位除了申請號、申請日與申請人英文名之外還有不同（案別、公告日、IPC、兩個引證數、申請人數，申請人的序號、中文名、國別與順序），都算該期失敗：不存 raw，下次重跑再抓。同一證書號的幾筆只差在這三欄時，依證書號當成一件（表的唯一鍵是證書號加申請人序號）：留檔裡第一筆（有申請號的優先於沒有的），其餘略過，略過那幾筆的申請號、申請日、英文名不入表，表上是留下那筆的。略過的每一筆都寫進該期的 `problems`，分三種：整筆只差申請號是「`<證書號> again with application <申請號>; kept <申請號>`」；解析出的欄位相同、表外內容（題名、圖式、發明人、代理人、Locarno 分類，不比）不同時尾端加「`; other content differs`」；申請日或申請人英文名也不同時尾端加「`; differs in application date, applicant English name`」（列出不同的欄）。略過的筆數記在 manifest 與 run metadata 的 `duplicates`，其中表外內容不同的記在 `duplicates_other_content`，申請日或英文名不同的記在 `duplicates_fields_differ`；fetch 與 apply 的輸出有這三個數的合計，apply 的 `years` 在有略過的年份也列。`problems` 最多只列 50 則，計數以這三欄為準。manifest 的 `grants` 和寫入的列都是略過後的件數，所以會比 `total-count` 少。實例都在 2013～2014 的設計案：卷 40 第 1 期 D151012 兩筆解析出的欄位相同，但 8 張圖式寬高不同、圖檔分放在兩個申請號的目錄（`other content differs`）；卷 40 第 9、14、17、24 期的 4 期，一張設計證書下有 2～10 個申請（040017 那組最多，申請號尾碼 U02～U11），分幾天申請，部分申請人英文名寫法不同（`differs in …`，表上是留下那筆的申請日與英文名）。2026-12-12 全量時，卷 40～41 有 15 期因同一證書號重複而整期失敗；PR #1563 修好後重跑存了 11 期，剩下這 4 期再由本規則補（[決定 7648681971](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7648681971)、[決定 7652040574](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7652040574)）。
  - **存法**：完整的檔存成 raw capture（`raw_payloads.source=tipo`，`<RAW_DIR>/tipo/<抓取日>/<sha256>.json`，實際是 `.json.gz`；內容是檔案文字與它的位元組數、SHA-256 的 JSON 包裝，讀回時核對兩個 SHA-256）。`DIR`（預設 `<資料目錄>/patent_gazette`，研究 volume 是 `/data/patent_gazette`）寫 `manifest.json`（每期的 FTP 路徑、`SIZE`、`MDTM`、回應、檔案與 capture 的 SHA-256、capture 路徑、抓取時間、公告日、件數、台灣申請人件數）與 `requests.jsonl`（每個請求一行：時間、命令、路徑、成功與否、回應、位元組數、秒數）。`raw_payloads` 的列由 `apply` 建，指向同一個檔，所以 raw 只存一份。
  - **請求規則**：同 host 間隔至少 3.5 秒、不重試；台北 21:15～23:30 與偶數整點前後 10 分鐘不送，`RETR` 另要開始後 10 分鐘也在時段外（一個檔約 2 分鐘），碰到就等到時段結束，命令自己等、不中斷；間隔睡完會再看一次時段。等候超過 60 秒先關掉連線、等完再連（伺服器會斷掉閒置的連線，回 421）。請求失敗、大小不符、檔案驗證不過都算一次失敗（失敗的請求與傳輸到一半的錯誤都關掉連線），**存下一期（或列完一個目錄）才歸零**，中途 `CONNECT`、`SIZE` 成功不歸零；連續 5 次就停（`aborted`），所以伺服器每期都截短或每期都斷線時，抓 5 期就停，不會整批抓完。驗證不過的期不存 raw，每次重跑都會重抓（看 `failed`）；raw 所在處可用空間不到 5 GiB 就停。`--max-requests` 送出這麼多個請求後停。已存的期不重抓；中斷後重跑就是續跑。
  - `--recheck`：已存的期也問 `SIZE`、`MDTM`，和存過的版本都不同時抓新版，存成該期 manifest 的 `revisions`（不取代原本那份）。
- `patent-gazette name-map [--dir DIR] [--manual FILE] [--out FILE] [--heads-out FILE [--part k/n]] [--heads FILE ...]`：產生名稱對照表 `DIR/name_map.json`（見下），0 個請求、不寫 DB。讀 55 個整包最花時間：`--heads-out` 只把每份申報的抬頭與附註候選存成 `.jsonl.gz`（`--part 1/4` 只做四份中的第一份，可以同時跑），`--heads`（每份一個）由存好的檔產生對照表，改規則時不必重讀整包；存好的檔和 DB 裡的整包對不上（少給一份、有整包讀不到、之後又存了新的整包）就 `refused`、列出 `raw_payloads` 的 id，不寫檔。不帶 `--heads`、直接讀整包時，有整包讀不到也一樣 `refused`。
- `patent-gazette apply [--dir DIR] [--name-map FILE] [--first-year Y] [--last-year Y] [--rematch]`：讀 manifest 的已存 raw（0 個請求）寫 `patent_grants`，持有研究 volume 的維護模式（另一個作業持有時 exit 75）。
  - 每期一列 `ingestion_runs`（`run_type=patent_gazette`、`request_key=patent_gazette:<卷期>`），記 `raw_payload_id`、兩個 SHA-256、`MDTM`、公告日、件數、台灣申請人件數、列數與對到、子公司、對不到、同名多家的計數；一期一個 commit。
  - 已寫且 capture 相同的期 `done_before`、寫入 0 列；可得日還不知道的期重讀已存的 raw 補上。
  - `--recheck` 抓到的新版只比對（新增、少掉、值不同的列數與前 20 個證書號，記在該期 run 的 `compared_revisions`、輸出的 `revisions`），**不覆蓋已寫的列**。`MDTM` 晚於公告日 60 天以上的期（抓到時就已重產，例 2023-06-01 期是 2026-06-09）列在 `regenerated_before_fetch`。
  - `--rematch`：對照表改過後，依新表重對已寫的列（不讀 raw）。
  - 台灣申請人 0 件的期（manifest 的 `taiwan_grants` 是 0）寫 0 列，列在輸出的 `no_taiwan_grants`；國別寫法讀錯也會是這樣，有列出就先看那期的 raw。

**每列**：`volume`、`issue`（卷、期）、`announce_date`（公告日）、`kind`（`B` 發明、`U` 新型、`S` 設計；2013-01-01～2013-09-21 的 27 期寫成 `B1`、`U1`、`S1`，2013-10-01 起是 `B`、`U`、`S`，證書號字首 I、M、D 和種類一一對應，研究讀第一個字母，#1574）、`certificate_number`、`application_number`、`application_date`、`ipc_main`（設計沒有）、`patent_citations`／`other_citations`（`refs/ref`、`orefs/oref` 的件數；該案沒有這個元素就留空，有元素沒有項目才是 0）、`applicant_count`、`applicant_seq`、`applicant_name_zh`、`applicant_name_en`、`applicant_country`、`instrument_id`、`parent_instrument_id`、`match_method`（`exact`／`manual`）、`match_basis`（`listing`／`xbrl`／`investees`／`mainland_investees`／`manual`）、`available_date`、`available_rule`、`source=tipo_patent_gazette`、`raw_payload_id`、`data_as_of`（公告日）、`collected_at`（抓取時間）。唯一鍵是（卷、期、證書號、申請人序號）。缺值留空、不補零。台灣申請人的案的**每一位**申請人都是一列（含外國的共同申請人），算台灣公司的件數時看 `applicant_country` 或 `instrument_id`。

**可得日**：`available_date` 是公告日之後第 2 個上市交易日（`available_rule=second_session_after_announce`；檔案時間是公告日次日，查不到幾點，[#1450 決定 7580581816](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580581816) 第 6 項）。研究 DB 有日 K 就看日 K，否則查已存的官方行事曆；都還不知道時留空，之後的 `apply`（不送請求）補上。研究只用 `available_date` 起的資料。

**名稱對照表**（`name-map`；放研究 volume、不進 repo、不寫死在程式；統籌 review 摘要與抽樣）：公報沒有統一編號，只能用名稱對。比較時名稱先解 HTML 實體（名單把罕用字寫成 `&#20870;`）、做 NFKC（全形轉半形）、去掉空白、「臺」當「台」、「(股)公司」當「股份有限公司」（名單的簡寫）、異體字換成同一個字（見下）、去掉開頭的「大陸商」（公報把大陸申請人寫成「大陸商…」，申報的大陸投資沒有這三個字；只去開頭這三個字，名稱中間的不動，#1572），然後**整串相同**才算對到，不做其他前綴或模糊比對。

- **異體字**（`VARIANTS`，#1572）：公報和申報寫法不同的字，兩邊都換成同一個字：啓→啟、峯→峰、爲→為、敍→敘、双→雙、宝→寶、羣→群。只收研究 DB 裡實際讓公司對不到的字（2026-12-13 唯讀查：未對到、以「公司」結尾的申請人名稱，換掉一個字後整串等於對照表名稱、日期也涵蓋的），一個字換一個字；不做簡繁轉換，要加字照同一個查法、附件數。

- **今天的全名**（`exact`、`listing`）：研究 DB 已存最新一份上市 `t187ap03_L`、上櫃 `mopsfin_t187ap03_O` 的公司名稱。
- **曾用名與下市公司當時的全名**（`exact`、`xbrl`）：研究 volume 已存的 MOPS 季度 XBRL 整包（2013Q1 起，含之後下市的公司）每家公司每季一份。依序看三個地方，前一個讀不到中文全名才看下一個（#1851）：
  1. 會計師報告的抬頭：「公鑒」前面的公司，中間隔著英文名、原名、「及子公司」、「董事會」也算。
  2. 查核報告開頭「○○公司及子公司民國…資產負債表」的○○公司。
  3. 附註「○○公司（以下簡稱本公司）」的○○公司。

  **附註用其他簡稱介紹的公司一律不當本身**：那多半是子公司，#1522 版讀不到抬頭時會拿它當公司本身。三個地方都沒有中文名（多半是抬頭只有英文名的 -KY）就沒有整包名稱，用今天名單的名稱。讀到的字串照下面修：
  - 前面黏著會計師姓名或標題時，標題之後、或前一個字不是中英文而且出現 2 次以上的最長寫法才是名稱；都只出現 1 次時取最長的。
  - 只出現 3 季以下、和同一家更常見（季數超過 3 倍）的名稱只差前面黏字或缺字的，併回常見的那個；最後一季的名稱不併，可能是剛更名。
  - 第一個字是罕用字、申報檔寫成「?」的，用同一家剛好多一個字的完整名稱（申報或今天的名單），沒有就留空。
  - 同一期間多算一個名稱的：附註的「本公司」還寫「有限公司」、抬頭已是「股份有限公司」；中文名前面黏著英文名；「新名(原舊名)股份有限公司」的新名；只有英文名的公司在附註後面加了「股份有限公司」。
  - 國籍前綴（「英屬開曼群島商」等）不自動去掉：去掉後可能剛好是子公司。今天名單的名稱和申報只差這個前綴時，兩個都算、期間相同。

  同一家連續幾季同一個名稱是一段：起日是這段第一季的前一季季初、迄日是最後一季季末加 183 天（季報在季後才申報，名稱可能在季中改）；最早一段沒有起日、最新一段沒有迄日。今天的全名和最後一段不同時，今天的全名從最後一季的季初起。
- **子公司**（`exact`、`investees`、`relation=subsidiary`）：`xbrl_investees`（#1466，Q4）持股超過 50% 的轉投資，名稱以「公司」結尾的，以報告年度的 1-1 到隔年 6-30 為期間。
- **大陸子公司**（`exact`、`mainland_investees`、`relation=subsidiary`，#1572）：`xbrl_mainland_investees`（#1466，Q4）`row_kind=investee` 的列，規則同上。`ownership` 兩張表單位相同（比率，1.0 是 100%），意義不同：國內表是「投資公司」欄那一家對被投資公司的持股，大陸表是本公司直接加間接的持股，經非全資中間層持有的會低於過半、不收。同一個名稱同一天在兩張表都是同一家母公司的子公司時算一家（`match_basis` 取 `investees`），母公司不同就是 `ambiguous`。
- **兩類子公司都**另欄標：`instrument_id` 空、`parent_instrument_id` 是母公司，**不併入母公司**；同一個名稱也是上市櫃公司本身時，算公司本身。
- **手動**（`manual`）：`--manual` 的 JSON 檔（`name`、`symbol`、`valid_from`、`valid_to`、`relation`、`note`；`exclude: true` 刪掉同名的其他項）。同一家公司同一天有 `exact` 也有 `manual` 時用 `manual`。
- **只收研究 DB 有的股票代號**（`instrument_type` 是 `stock`／`ipo`）；代號對到哪一個 `instruments` 列：只有一列就是它，有兩列（轉上市櫃）取日 K 涵蓋公告日、否則最接近的那一列。
- **同一天兩家**（不同代號、或同代號一家是本身一家是子公司以外的情形）都涵蓋的名稱不對（`ambiguous`），只計數。
- 對照表的 `counts`：各來源的項數、代號數、有名稱的代號數、不在市的代號數與有名稱的、整包最新名稱和今天名單相同與不同的家數；`inactive_unnamed` 列出沒有任何名稱的不在市代號（明細在 volume，不貼 Issue）。改了對照表用 `apply --rematch` 重對，0 個請求。

**限制**（PT1 登記時要處理）：
- **沒有中文名稱的 -KY**（#1851）：抬頭只有英文名、又不在今天名單上的公司沒有名稱；其中 3 家 #1522 版有名稱，但那是子公司的。
- **去掉國籍前綴的名稱不算本身**（#1851）：申報與今天名單都帶「英屬開曼群島商」等前綴的，公報用不帶前綴的寫法時對不到，#1522 版有 3 項這樣的名稱。「新名(原舊名)」那種寫法補的新名，若公司同一期間把它列在自己的轉投資表，也不算本身（1 家）。
- **子公司只在轉投資表寫全名的年度算子公司**（#1851）：不再被當成本身的子公司，公告日不在那些年度的就對不到，專利有 2 家、137 列。其中 132 列是同一家：它的轉投資表 2014～2023 年寫簡稱，和公報的全名不同。
- **原檔自己打錯字的名稱**會留在對照表（各 1～4 季），對不到公報。
- **對到的數是下限**：只用整串相同的全名；子公司另欄、不併入；以個人或研究機構名義的申請、名稱打錯或公報寫法和申報不同的（異體字表以外）都對不到。2012 年以前沒有整包，之前下市的公司沒有當時的全名。
- **金控旗下的銀行多半對不到**：銀行與金控的轉投資以 `table_kind=bank` 寫進 `xbrl_investees`，但幾家金控申報的是簡稱（「…銀行」、「…銀行(股)公司」，沒有「商業」），不以「公司」結尾或不等於公報的全名。2026-12-13 唯讀查，舊表沒對到、名稱含「商業銀行」的申請人 16 個名稱、1,085 列（#1522 回報）：申報寫簡稱的 4 家 964 列；全名在表上、但公告日在期間之後（最新一份 Q4 只涵蓋到 2026-07-02）93 列、在期間之前（金控還沒持有或還沒申報）20 列、同一天兩家 2 列；持股不到一半 3 列；不是上市櫃子公司 3 列。沒有納入（[決定 7666722870](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7666722870) 第 5 點）。
- **上市前就對到的專利**：名稱涵蓋的期間不看上市日，上市前公告的專利也會對到（#1522 回報 8,084 件、382 家，公告日早於那家公司的第一根日 K）；研究要自己用上市日（第一根日 K）篩選。`available_date` 是專利的可得日，篩不掉上市前的專利。
- **子公司關係用年報 Q4 的持股**，報告在隔年才公開，用它決定「是不是子公司」有一點前視，只影響歸屬、不影響件數與日期。
- **PT1 要幾年的專利累積**：2013-01 起的核准案，要累積幾年才有穩定的分子，約 2016 年起可用。
- **引證只存計數**：被引專利只有國別與號碼、沒有 IPC，外國專利對不回技術領域；PT2（原創性）要明細時從已存的 raw 重讀（0 個請求）。
- **重產的檔**：`patent.xml` 會重產（2023-06-01 期是 2026-06-09），抓到的是當時伺服器上的版本，不一定是公告當天的內容；這些期列在 `regenerated_before_fetch`。

**研究 DB 的回補**（PR 合併、master CI 綠後，由統籌在 #1522 各留一則 `決定：` 起跑抓取與寫入，不插隊；`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1522 的 backend image（master build）；R 同「跑一批」
# 1. 抓取（要連網，不寫 DB，可以和別單的研究 DB 寫入同時跑）：每批開始前量主機 df -h /，可用不到 5 GiB 就停下回報
docker run -d --name research-1522-fetch "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli patent-gazette fetch --first-year 2013 --last-year 2016 > /data/logs/1522-fetch-1.json 2> /data/logs/1522-fetch-1.err'
# 之後 2017～2020、2021～2023、2024～2026 各一批；中斷了照原命令重跑（已存的期不重抓）
# 2. 對照表（0 個請求；#1466 寫完 xbrl_investees 之後）
docker run --rm --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli patent-gazette name-map > /data/logs/1522-map.json 2> /data/logs/1522-map.err'
# 3. 寫入（研究 volume 同時只有一個寫入者：先 docker ps；持有維護模式）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run -d --name research-1522-apply --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli patent-gazette apply > /data/logs/1522-apply.json 2> /data/logs/1522-apply.err'
# 冪等：fetch 重跑不重抓已存的期。只含舊路徑（2013～2017）的批次重跑 0 個請求；含民國年目錄的批次，範圍內有 manifest 最新的一年或今年時，重列那一年（CONNECT＋LIST 2 個請求）。apply 第二次寫入 0 列
```

**試跑**（2026-12-12，暫存 DB：研究 DB 的 `instruments` 與三檔的日 K，對照表由研究 DB 唯讀產生；[#1522](https://github.com/YiCheng0608/stock-lab/issues/1522) PR）：
- **抓取**：實抓 2016-06-01（卷 43 第 16 期，`/ftp/` 路徑）與 2023-06-01（卷 50 第 16 期，民國年路徑）兩期，共 12 個請求（含 2 次連線）；本單開發合計 16 個請求：核對 `index.xml` 的 curl 1 個，FTP 15 個（含 4 次連線；中途停掉的一次 3 個，舊路徑那期等候後遇 421 失敗而重抓 4 個）。兩期都回 `226`，收到的位元組數等於 `SIZE`；傳輸約 235 KB/s，一期 94～136 秒；前一期的 SHA-256 和 #1450 評估存的檔相同。raw gzip 後約原檔的 11%（32.5 MB → 3.7 MB、22.9 MB → 2.7 MB）。
- **件數**：2016-06-01 期 2,552 件、台灣申請人 1,548 件，2026-12-01 期（讀評估存的檔）2,017 件，和 #1450 回報相同；2023-06-01 期 1,654 件、台灣申請人 977 件（評估時只收到 94%）。
- **對照表**：61 分鐘（55 個 XBRL 整包），2,289 個代號中 2,168 個有名稱，不在市的 294 個中 173 個有名稱；整包最新名稱和今天名單相同 1,928 家、不同 34 家（改名、KY 公司、造字）。
- **寫入**：兩期 2,756 列，各約 3 秒，記憶體峰值 163 MiB；第二次跑 `done_before` 2、寫入 0 列。台灣申請人的案對到上市櫃：2016-06-01 期 472 件（149 家）、子公司另標 17 件；2023-06-01 期 306 件（138 家）、子公司 26 件（`xbrl_investees` 還在 #1466 回補，子公司數會再多）；對到的公司中 13 家之後下市。可得日 2016-06-03、2023-06-05。
- **全量估計**：2013-01 起每年約 36 期、共約 500 期，傳輸約 20 小時，加上避開的時段約 1～2 天（可分批）；raw gzip 後約 1.6 GB；寫入約 30 分鐘；DB 約 70 萬列、約 220 MB（試跑兩期 2,756 列連索引 885 KB，每列約 320 bytes；一期 1,100～1,700 列，比 #1450 估的「60 萬列、< 100 MB」大）。

**研究 DB 的實跑**（台北 2026-12-13 12:29～13:03，image `t1522-research:da4afa53`；[回報 7666478664](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7666478664)）：
- **寫入**：503 期（2013-01 起；2026 年第 36 期 12-21 才出），寫入 573,348 列，1,997 秒，峰值記憶體 371 MiB，DB 多 185 MB。失敗、可得日待補、台灣申請人 0 件的期都是 0。同一證書號重複略過 44 筆（表外內容不同 30、欄位不同 14）。第二次跑 503 期都是 `done_before`，寫入 0 列。
- **件數**：台灣申請人的案 527,496 件（去重後；28 個證書號出現在兩期）。對到上市櫃本身 166,713 件、1,488 家（`xbrl` 1,486 家、`listing` 3 家）；子公司 11,875 件、母公司 354 家；`ambiguous` 441 列；之後下市 104 家、10,483 件，轉板 18 家、296 件。
- **對照表**（#1522 版，異體字與大陸子公司之前）：14,321 項，`investees` 11,657、`xbrl` 2,596、`listing` 68；2,289 個代號中 2,168 個有名稱。
- **對照表修正**（2026-12-24，#1851，`ca8b150a`）：21,955 項，`investees` 11,657、`mainland_investees` 7,803、`xbrl` 2,437、`listing` 58；2,289 個代號中 2,166 個有名稱。重對變動專利 586 列、商標 252 列、美國專利權利人 124 列，再跑一次都是 0 列，列數與公報原始欄位不變。#1522、#1747 版的對照表另存成 `name_map.2026-12-13.json`、`us_name_map.2026-12-22.json`；重對前三張表的對照欄、差異與抽樣在 `evidence/1851/`（附 `SHA256SUMS`）。
- **人工核對**：分層抽 20 個申請人，20 個都對。#1572 補異體字與大陸子公司後重產 `name-map` 加 `apply --rematch`，結果補在 #1572。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 每年的期數、件數、台灣申請人件數、對到上市櫃的件數與家數
select strftime('%Y', announce_date) year, count(distinct volume * 1000 + issue) issues,
       count(distinct certificate_number) taiwan_grants,
       count(distinct case when instrument_id is not null then certificate_number end) matched_grants,
       count(distinct instrument_id) companies,
       count(distinct case when parent_instrument_id is not null then certificate_number end) subsidiary_grants
from patent_grants group by 1 order by 1;
-- 對到之後下市的家數
select count(distinct g.instrument_id) from patent_grants g join instruments i on i.id = g.instrument_id
where i.status != 'active';
-- 各期的件數、對應計數、失敗與重產
select request_key, status, error, json_extract(sl_json(metadata_json), '$.grants'), json_extract(sl_json(metadata_json), '$.taiwan_grants'),
       json_extract(sl_json(metadata_json), '$.matched'), json_extract(sl_json(metadata_json), '$.subsidiary'),
       json_extract(sl_json(metadata_json), '$.ambiguous'), json_extract(sl_json(metadata_json), '$.mdtm')
from ingestion_runs where run_type = 'patent_gazette' order by request_key;
-- 每年對到上市櫃的件數裡，公司之後下市的件數與家數（AC-3）
select strftime('%Y', g.announce_date) year,
       count(distinct g.certificate_number) grants, count(distinct g.instrument_id) companies
from patent_grants g join instruments i on i.id = g.instrument_id
where i.status != 'active' group by 1 order by 1;
-- 對應方法與依據的家數與件數（AC-4；子公司算母公司的家數）
select match_method, match_basis, count(distinct coalesce(instrument_id, parent_instrument_id)) companies,
       count(distinct certificate_number) grants
from patent_grants where match_method is not null group by 1, 2 order by 1, 2;
-- 可得日待補的列
select count(*) from patent_grants where available_date is null;
```

## 商標公報（#1748）

研究 DB 的 `trademark_registrations`（一期、一件、一位公司權利人一列，只存權利人有台灣地址的案；個人不寫列），來源是智慧局商標註冊案公報 2011-09（卷 38 第 17 期）起每期的 `RegContent.xml`，給 TM1（近 12 個月新註冊商標數，Hsu 等 2022）用。來源、端點與使用條件見 [DATA_SOURCES「商標公報」](../DATA_SOURCES.md#商標公報)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫期別、年度與計數；含權利人名稱的明細放 `<資料目錄>/evidence/1748/`。**正式 DB 只有 0083 建的空表**，不寫入、沒有 daily 步驟。

**命令**（[`worker.trademark_gazette`](../../backend/worker/trademark_gazette.py)，[CLI](CLI.md#現有-worker-cli)）：抓取與寫入分開，都只在研究 DB 的環境跑。TLS、完整性（位元組數等於 `SIZE`）、間隔、避開的時段、失敗計數、磁碟下限、raw 的存法與名稱對照的規則都和[專利公報](#專利公報1522)相同，這裡只寫不同的地方。

- `trademark-gazette fetch`：不寫 DB、不持有維護模式。
  - 期別讀 `bulletin/detail`（每次跑 1 個 HTTP 請求，不帶使用者或專案的資訊），清單裡有一筆讀不懂就整次失敗，不會漏期；第一期到最新一期之間清單沒有的期列在 `missing_in_listing`。
  - 檔內沒有卷期，用公告日核對：第 1 期是 1 月 1 日、第 2 期是 1 月 16 日，一年 24 期。多數案的 `SDate` 不是這一天，那期算失敗、不存；少數案不同時照存，列在 `problems`、件數在 `other_dates`。`problems` 與錯誤訊息只寫有公司權利人的註冊號，其他的不寫號碼。
  - 件數不等於 `total-count`、同一註冊號兩筆內容不同，也算失敗；內容相同的重複只留一筆（`duplicates`）。
  - 沒有 `--recheck`：檔案重產後的新版不比對，存的是第一次抓到的版本。
- `trademark-gazette apply`：寫 `trademark_registrations`，每期一列 `ingestion_runs`（`request_key=trademark_gazette:<卷期>`）、一個 commit。對照表直接讀專利的 `patent_gazette/name_map.json`；商標才要的手動項目加進同一份手動檔，重產 `name-map` 後兩邊各跑一次 `apply --rematch`（商標這邊會連同各期 run metadata 的對照計數一起重算）。

**每列**：`volume`、`issue`、`announce_date`（該期公告日）、`register_number`、`application_number`、`filing_date`、`mark_type`（`0` 商標、`1` 團體商標、`2` 證明標章、`3` 團體標章）、`service_mark`、`classes`（尼斯類別，例 `009,035`）、`class_count`、`owner_count`、`owner_seq`（檔內順序）、`owner_name_zh`、`owner_name_en`、`owner_region`（縣市；外國是國別）、`instrument_id`、`parent_instrument_id`、`match_method`、`match_basis`、`available_date`、`available_rule`、`source=tipo_trademark_gazette`、`raw_payload_id`、`data_as_of`、`collected_at`。唯一鍵是（卷、期、註冊號、權利人序號）。缺值留空、不補零。有台灣權利人的案，每一位**公司**權利人是一列，含外國的共同權利人；`owner_count` 是原檔的權利人數，`owner_seq` 是原檔的位置，中間缺號就是還有沒寫列的權利人。算件數時用 `count(distinct register_number)`；全部是個人的案不在表裡，台灣權利人總件數看 run metadata 的 `taiwan_cases`。

**可得日**：公告日之後第 2 個上市交易日，規則與補法同專利。2011-09～2014-07 的期是 2014-08 事後一次上架，可得日仍照公告日推，是假設。

**個人權利人不寫列，只逐期計數**（`withheld`；[決定 7949401421](https://github.com/YiCheng0608/stock-lab/issues/1748#issuecomment-7949401421) 第 3 點：留註冊號就查得到是誰）。解析時就把不是公司的名稱丟掉，之後的列、log、錯誤訊息與 manifest 都拿不到。算公司的規則（中文名優先，沒有中文名才看英文名）：
- 中文名去空白後以「公司」結尾（有限公司、股份有限公司、分公司等）；只有字尾沒有名字的不算。
- 整串是英文時，以 `LTD`、`LIMITED`、`INC`、`INCORPORATED`、`INCORPORATION`、`CORP`、`CORPORATION`、`COMPANY`、`LLC`、`LLP`、`PLC`、`GMBH` 結尾（`Co., Ltd.` 屬 `LTD`）。單獨的 `CO` 不算，它也是姓氏。
- 「某某即某某公司」（「即」前面有兩個字以上）與名稱裡有「、」「；」「/」（含全形）的一律不算公司；中文名裡有逗號的也不算（英文的 `Co., Ltd.` 不受影響），可能含個人姓名；2026-12-22 核對過，對照表以「公司」結尾的名稱有 12 個因此對不到，都是申報裡的海外子公司寫法，沒有上市櫃公司本身。
- 開頭是「常見姓氏＋一到兩個字＋及／與／和」的也不算公司：這三個字常是公司名稱的一部分，只有前段像人名時才擋。2026-12-23 掃過全部 368 期，這條擋下 34 個名稱、65 筆（會寫列的 14 個，其餘 20 個的案沒有台灣權利人），沒有對得到上市櫃本身或子公司的；對照表另有 7 個海外子公司寫法因此對不到。
- 公司的英文名另外要自己以上列英文字尾結尾才存。
- 學校、協會、基金會、機關也不寫列。名稱裡有「公司」卻不算公司的位數在 `withheld_company_word`。

**台灣地址**：地址以台灣縣市（含 2010、2014 年改制前的名稱）或縣轄市開頭；只存縣市，後面的字不存。看不出是縣市也不像國名的地址，`owner_region` 留空。

**每期的計數**（`ingestion_runs.metadata_json`）：`cases`（總件數）、`taiwan_cases`（台灣權利人件數）、`rows`。有台灣權利人的案，每位權利人恰好算一種：寫列的是 `matched`（上市櫃本身）、`subsidiary`、`ambiguous`（同名多家）、`unmatched`、`no_instrument`；不寫列的是 `withheld`（不是公司）、`no_name`（沒有名稱）。另有 `no_address_owners`、`no_address_companies`（地址空白的權利人與其中的公司）、`unread_addresses`（有寫但看不懂的地址，例 `TAIWAN`，不當台灣）、`unread_places`（像地名但不在縣市清單的地址）、`other_dates`、`duplicates`、`problems`。

**限制**（TM1 登記時要處理）：
- **對到的數是下限**，原因同專利；2012 年以前沒有 XBRL 整包，之後下市的公司對不到，研究從 2013 年起用。
- **子公司只到最新一份 Q4 之後的 6-30**：2026-12-22 用現有對照表試，2026-12-01 期的子公司是 0 件，要等對照表更新後 `--rematch`。
- **地址空白的權利人不算台灣**：全部 368 期有 3,188 位（公司 2,691 位），其中 55 筆對得到上市櫃（本身 8 家，另 4 家是透過子公司），因此沒有收。
- **件數集中**：一期裡最多的一家可占對到件數的二到四成，用件數排序前要先定標準化。
- **檔案會重產**：抓到的是伺服器當時的版本；`MDTM` 記在 manifest 與 run metadata。

**研究 DB 的回補**（由統籌在 #1748 各留一則 `決定：` 起跑；`IMG` 是含 #1748 的 backend image，`R` 同「跑一批」）：

```bash
# 1. 抓取（要連網，不寫 DB）
docker run -d --name research-1748-fetch --memory 1g --memory-swap 1g "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli trademark-gazette fetch > /data/logs/1748-fetch.json 2> /data/logs/1748-fetch.err'
# 2. 寫入（研究 volume 同時只有一個寫入者；研究 DB 已在 head 時不跑 init-db）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db
docker run -d --name research-1748-apply --network none "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli trademark-gazette apply > /data/logs/1748-apply.json 2> /data/logs/1748-apply.err'
```

**試跑**（2026-12-22，暫存 DB，0 個請求：讀 #1549 存的三期原檔與研究 volume 的對照表）：2014-06-01、2018-06-01、2026-12-01 三期 9,345 件、台灣權利人 6,843 件，寫入 3,963 列，另有 2,998 位權利人不是公司、只計數；6.9 秒，記憶體峰值 187 MiB；對到本身 141／131／182 件（45／45／38 家）。每列連索引約 295 bytes。

**研究 DB 的實跑**（台北 2026-12-22 23:36～2026-12-23 04:55，抓取 image `t1748-research:01a28ca6`、寫入 `t1748-research:7dfa1564`；每年的計數、抽樣與核對在[回報 7967509257](https://github.com/YiCheng0608/stock-lab/issues/1748#issuecomment-7967509257)）：
- **範圍**：卷 38 期 17（2011-09-01）～卷 53 期 24（2026-12-16）共 368 期，沒有缺期，件數與公告日都相符；每年台灣權利人件數和 data.gov.tw 6436 差 -0.02%～+0.69%。
- **寫入**：484,085 列、482,933 件，416 秒，記憶體峰值 373 MiB；raw gzip 222 MB，DB 多 155 MB。期別齊全後再跑一次 `fetch` 是 0 個 `RETR`，第二次 `apply` 寫入 0 列。
- **對照**（權利人數）：對到本身 47,717（1,577 家）、子公司 9,410、同名多家 1,160、對不到 425,798；不是公司、只計數的 354,438 位。
- **2011、2012 年的子公司是 0**：對照表的子公司從 2013 年起才有，不是當時沒有註冊；算子公司的件數從 2013 年起用。

## 美國專利（#1747）

研究 DB 的四張表，來源是美國專利商標局 PatentsView 最終版（1976～2024-12-31，Zenodo record 15783125，`source=patentsview_zenodo_20241231`），給專利原創性（#1314 第 94 項）與公司之間的技術相近度（第 95 項）用。來源、授權與使用條件見 [DATA_SOURCES「美國專利（PatentsView）」](../DATA_SOURCES.md#美國專利patentsview)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，Issue 與 PR 只寫年度與計數（驗收要的個別值除外）。**正式 DB 只有 0084 建的空表**，不寫入、沒有 daily 步驟。不和 `patent_grants`（智慧局）混。

**收哪些專利**：有國別 `TW` 的權利人，或權利人名稱在核准日對到上市櫃公司（本身或子公司）的；撤回（`withdrawn`）的不收。

| 表 | 一列是 | 欄位 |
| --- | --- | --- |
| `us_patents` | 一件收下的專利 | `patent_id`、`patent_date`（核准日）、`patent_type`（utility、design、reissue…）、`available_date`、`available_rule`、`source`、`raw_payload_id`、`data_as_of`（2024-12-31） |
| `us_patent_assignees` | 收下的專利的一位權利人（含外國的共同權利人） | `patent_id`、`assignee_sequence`、`assignee_id`、`organization`、`country`、`assignee_type`、`instrument_id`、`parent_instrument_id`（子公司的母公司，不併入）、`match_method`、`match_basis`（`patent_grants`／`manual`） |
| `us_patent_classes` | 收下的專利與它們引用的專利的一個 CPC 小類 | `patent_id`、`scheme`（`cpc_current`）、`class_code`（例 `H01L`）、`sequence`（該小類最小的 `cpc_sequence`） |
| `us_patent_citations` | 一件專利引用另一件，兩件至少一件是收下的 | `patent_id`（引用方）、`cited_patent_id`、`citation_category`、`citing_date`（引用方核准日） |

- 缺值留空、不補零。被引專利沒有類別就沒有列，是「不知道」，不是 0 類。權利人是個人的 `organization` 留空，不存姓名。
- `raw_payload_id` 指向該檔的下載紀錄（DOI、網址、大小、MD5、SHA-256、時間），不是 zip。
- 同一對引用重複出現只留第一筆；引用方沒有核准日的（撤回或不在 `g_patent`）不收，兩者的筆數記在寫入紀錄的 `counts`。

**可得日**：`available_date` 是核准日之後第 2 個上市交易日（`second_session_after_grant`；USPTO 週二公告，是台北週二晚上）。核准日早於研究 DB 第一個交易日（2004-02-11）的留空，`available_rule=before_first_session`：這些在任何研究日都已公開。**算 T 日已知的專利或引證時，條件一律寫 `(available_date <= T or available_rule = 'before_first_session')`**；只寫 `available_date <= T` 會把 2004-02-11 以前核准的專利整批漏掉。引證表只有核准日，T 當天看得到的引證是 `citing_date` 不晚於 T 當天看得到的最後一個核准日（下面的 SQL）。

**哪些是「現在的值」**（2024-12 那版，不是核准當時的）：`assignee_id`、`organization`、`country`（消歧後的歸屬）與 `cpc_current`（重新分類過）。核准日、引用了誰是核准時就固定的。核准當時的 CPC（`g_cpc_at_issue`）不入表，只在寫入紀錄的 `class_years` 記每年小類集合和現在不同的件數。

**名稱對照**（`us_name_map.json`，放研究 volume、不進 repo）：`patent_grants` 裡已對到公司的列，它的英文申請人名就是那家公司（或子公司）的英文名，期間是 `name_map.json` 給那個中文名的期間，相連的合併。比較時轉大寫、`&` 當 AND、去標點與空白、去尾端的 CO、LTD、CORP、INC 等與開頭的 THE，**整串相同**才算。同一天對到兩家的不對（`ambiguous`）。四個字母以內的名稱（例如縮寫）在國外常是別家公司，只對國別 `TW` 的權利人。**公司本身只對國別 `TW`、空白、`CN`、`HK`、`KY`、`VG`、`SG` 的權利人**（`SELF_COUNTRIES`）：其他國家的同名多半是別家公司，不對，筆數記在 `counts` 的 `foreign_names_left_out`；子公司不分國別，與公司本身同名的算本身（[決定 7961656987](https://github.com/YiCheng0608/stock-lab/issues/1747#issuecomment-7961656987)）。手動檔可寫成 `{"patent_grants": [...], "us_patents": [...]}`（只有清單的舊寫法等於只有 `patent_grants` 段）；`us_patents` 段的項目有 `name`（英文）、`symbol`、`valid_from`、`valid_to`、`relation`，`exclude: true` 刪掉橋上的同名項，`taiwan_only: true` 限定國別 `TW`。

**換了對照表**（#1851）：`us-patents name-map` 以 `patent_grants` 已對到公司的列為橋，所以要依序跑 `patent-gazette apply --rematch`、`us-patents name-map`（要帶 `--manual`）、`us-patents apply --rematch`；漏了中間那步，最後一步會印 0 列，看起來像正常。zip 已刪，用 `us-patents apply --rematch` 依新的 `us_name_map.json` 重對已寫的權利人列（0 個請求、不讀 zip），先加 `--dry-run` 看會變動幾列。整批一個 transaction，commit 前核對四張表的列數與權利人表對照欄以外的內容都沒變，不符就 rollback；寫入紀錄的對照表雜湊（`inputs`）與逐年計數（`years`）一起更新、另記 `rematched`；`counts`（含 `foreign_names_left_out`）仍是第一次寫入時的值，重對不更新。

**限制**：
- **`--rematch` 只改表裡已有的列**（#1851）：表裡只收有台灣權利人、或寫入當時對得到公司的專利。新對照表才認得的公司，專利的權利人全在台灣以外的就不在表裡，補不到，件數要有 zip 才算得出來。反過來，因舊對照才收進來、現在對不到的專利會留在表裡：2026-12-24 重對後是 0 件。
- **更名前的英文名**（#1851）：英文名的期間跟著公報那個中文名走。公司更名但英文名沒變時，更名前核准的專利對不到，2026-12-24 重對因此少 2 列（1994、2000 年，1 家）。
- 資料凍結在 2024-12-31，之後的版本要 MyUSPTO 帳號，沒有申請。
- 對到的數是下限。橋從 2013 年開始，2013 年以前下市的公司沒有英文名，有倖存者偏差，研究從 2013 年起用。沒在台灣申請過、英文寫法不同的也對不到。上面那些國別以外的本公司列不計（例如新唐在日本、台積電在美國與日本的權利人列）。
- 子公司的期間來自年報（2013 年起），所以 2013 年以前的子公司件數是 0：是對照的期間從 2013 年起、對不到，**不是當時沒有專利**。
- **`cpc_current` 不是核准時的類別**：2015 年起核准的專利，每年 33.6～40.9% 現在的小類集合和核准時不同。`g_cpc_at_issue` 裡，收下的專利從 2013 年核准的才開始有（2013 年 172 件、2014 年 4,366 件，2015 年起才完整），更早的年份量不出重新分類的比例。
- **被引專利沒有類別的**（1,532,817 筆引用裡 234,899 筆，15.3%）幾乎都是設計專利（173,684）與 1976 年以前的發明（55,911，來源從 1976 年起）；其他類型 4,281、1976 年起的發明 1,023。算原創性前要先定這些怎麼處理，不能當成 0 類。
- 改名的公司會漏對：`organization` 是 2024-12 消歧後的名稱，期間卻照核准日算。名稱在對照表、核准日不在期間內的，寫入紀錄的 `years` 另計為 `out_of_period`，不算進 `unmatched`。
- 上市前核准的專利也會對到，研究要自己用上市日篩。

**跑法**（抓取與寫入各等統籌在 #1747 放行；研究 DB 同時只有一個寫入者）：

```bash
# IMG＝含 #1747 的 backend image；R 同「跑一批」。先看 df -h /（至少 9 GiB）與 docker ps
M=(--memory 1g --memory-swap 1g)
docker run -d --name research-1747-fetch "${M[@]}" "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli us-patents fetch > /data/logs/1747-fetch.json 2> /data/logs/1747-fetch.err'
# partial 就看 failed，照原命令再跑一次會從斷點續抓
docker run --rm --network none "${M[@]}" "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli us-patents name-map --manual /data/patent_gazette/name_map_manual.json > /data/logs/1747-map.json 2> /data/logs/1747-map.err'
# --manual 沒有預設值：漏掉會少手動檔的名稱（鴻海等），也不報錯
# 統籌 review us_name_review.json 之後
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run -d --name research-1747-apply --network none --memory 2g --memory-swap 2g "${R[@]}" "$IMG" \
  sh -c 'python -B -m worker.cli us-patents apply > /data/logs/1747-apply.json 2> /data/logs/1747-apply.err'
# 核對過才刪 zip
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli us-patents drop-zips
```

**研究 DB 的實跑**（台北 2026-12-23，image `t1747-research:f7cec412`；[寫入 7965766620](https://github.com/YiCheng0608/stock-lab/issues/1747#issuecomment-7965766620)、[年度計數與抽樣 7965912466](https://github.com/YiCheng0608/stock-lab/issues/1747#issuecomment-7965912466)、[引證與 CPC 7965913183](https://github.com/YiCheng0608/stock-lab/issues/1747#issuecomment-7965913183)）：
- `apply` 03:38～04:02，24 分鐘，上限 2 GB 沒有 OOM；寫入 `us_patents` 235,239、`us_patent_assignees` 253,559、`us_patent_classes` 1,340,718、`us_patent_citations` 2,623,046，共 4,452,562 列。第二次 `apply` 0 列、第二次 `fetch` 0 個請求。
- 2026-12-24 換對照表後重對（#1851，`apply --rematch`，`ca8b150a`）：權利人 124 列變動，四張表的列數與其他欄位不變，再跑一次 0 列。
- `stock.db` 只多約 28 MB，其餘用掉原本的空頁。核對後已用 `drop-zips` 刪掉六個 zip（3.5 GB），manifest 留著。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 每年國別 TW 的件數、對到本身、子公司、之後下市的件數與家數
select strftime('%Y', p.patent_date) year,
       count(distinct case when a.country = 'TW' then p.patent_id end) taiwan,
       count(distinct case when a.instrument_id is not null then p.patent_id end) matched,
       count(distinct a.instrument_id) companies,
       count(distinct case when a.parent_instrument_id is not null then p.patent_id end) subsidiary,
       count(distinct case when i.status != 'active' then p.patent_id end) delisted,
       count(distinct case when i.status != 'active' then i.id end) delisted_companies
from us_patents p join us_patent_assignees a using (patent_id)
left join instruments i on i.id = a.instrument_id group by 1 order by 1;
-- 對不到與同名多家（權利人列數）、重新分類的件數，都在寫入紀錄
select json_extract(sl_json(metadata_json), '$.years'), json_extract(sl_json(metadata_json), '$.class_years')
from ingestion_runs where run_type = 'us_patents';
-- 每年引用的專利裡有 CPC 的比例
select strftime('%Y', c.citing_date) year, count(*) citations,
       avg(exists (select 1 from us_patent_classes k where k.patent_id = c.cited_patent_id)) with_class
from us_patent_citations c join us_patents p on p.patent_id = c.patent_id group by 1 order by 1;
-- T 當天已知的專利（:t）
select count(*) from us_patents
where available_date <= :t or available_rule = 'before_first_session';
-- T 當天看得到的被引次數（:patent、:t）
select count(*) from us_patent_citations where cited_patent_id = :patent
  and citing_date <= (select max(patent_date) from us_patents
                      where available_date <= :t or available_rule = 'before_first_session');
```

## 原物料與能源價格（#1559）

研究 DB 的 `commodity_prices`（一個來源、一個序列、一個期間、一個版本一列），來源兩個、**不合併、不混來源**：EIA 的油氣現貨日價（`source=eia_spot`：WTI `RWTC`、Brent `RBRTE`、Henry Hub `RNGWHHD`）與主計總處的進口物價基本分類指數（按 HS，月；`source=dgbas_import_price`，新台幣與美元計價各 66 項）。給 RM1（各產業吃到的能源與原料成本變化，#1555 提問第 1.1 節的暫稱）用。來源、端點、授權與使用條件見 [DATA_SOURCES「原物料與能源價格」](../DATA_SOURCES.md#原物料與能源價格)：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**，EIA 註明「Source: U.S. Energy Information Administration」；Issue 與 PR 只寫序列代碼、期間與計數（驗收要的個別值除外）。**正式 DB 只有 0079 建的空表**，不寫入、沒有 daily 步驟、scheduler 不動。

**命令**：[`worker.commodity_prices`](../../backend/worker/commodity_prices.py)（[CLI](CLI.md#現有-worker-cli)）`commodity-prices backfill [--file KEY ...] [--reapply] [--max-requests N] [--request-log FILE]`。只在研究 DB 跑（DB 旁沒有 `research-db.json` 就 `refused`、exit 2，不開 session、不送請求），持有研究 volume 的維護模式。

- **問什麼**：只有 5 個固定網址（`FILES`；`refused_url` 擋其他網址，不跟轉址）：`www.eia.gov` 的 `hist_xls/RWTCd.xls`、`RBRTEd.xls`、`RNGWHHDd.xls`，`ws.dgbas.gov.tw` 的 `pr0302a1m.xml`（新台幣）、`pr0301a1m.xml`（美元）。`--file` 只做其中幾個（`eia_rwtc`、`eia_rbrte`、`eia_rngwhhd`、`dgbas_pr0302a1m`、`dgbas_pr0301a1m`）。
- **請求**：間隔至少 3.6 秒、每個只試一次；台北 21:15～23:30 與偶數整點前後 10 分鐘等待；不是 200、或連線失敗算失敗，連續 3 個就停。User-Agent `stock-lab-research/1.0`。每個請求在請求紀錄（預設 `<資料目錄>/commodity_prices/requests.log`）附加一行：台北時間、回應碼、位元組數、Content-Type、網址（連線失敗是 `000 0 -` 加錯誤）。
- **raw 與重抓**：同一個台北日已存的檔不重抓（manifest `commodity_prices:<檔>:<日期>`）。抓到的檔先解析，讀不了的（錯誤頁）不存、該檔失敗、下次再問；檔案本身的 sha256 和該檔上一份已存的相同時不另存 raw（`same_sha256`），沿用上一份。raw 是回應位元組的 JSON 包裝（`source=eia`／`dgbas`，`app.raw_paths` 的 `.gz`），manifest 記 `file_sha256`（檔案本身的）、`bytes`、EIA 的 `release_date`、每個序列的起訖、有值筆數、空白期間與負值期間（`series_summary`）。`--reapply` 改讀各檔最後一份 raw（0 個請求）。
- **讀檔**：EIA 是 BIFF8 xls（`occupation_survey.read_xls`），第 2 個工作表 `Data 1` 的 `Sourcekey` 列要等於序列代碼、`Date` 列要等於序列名稱與單位，之後一天一列（Excel 日期序號、值）；只有日期沒有值的列（Henry Hub 2018-01-05）存空值。進口物價是 XML，只存 `TYPE=原始值`（指數；年增率由它算得出，不存），`Item` 去掉「(指數基期：…)」當名稱、基期放 `unit`。值不是數字的格讓整個檔失敗（不寫任何列）。
- **每列**：`source`、`series_code`（EIA 的 Sourcekey；進口物價是幣別加項目，如 `TWD:27能源礦產品`、`USD:原油`）、`series_name`、`unit`（EIA `Dollars per Barrel`／`Dollars per Million Btu`；進口物價 `指數(民國110年=100)`）、`currency`（`USD`／`TWD`）、`frequency`（`D`／`M`）、`period`（`YYYY-MM-DD`／`YYYY-MM`）、`value`、`value_status`（`value`／`blank`）、`vintage`、`available_date`、`available_rule`、`raw_payload_id`、`collected_at`。唯一鍵（`source`、`series_code`、`period`、`vintage`）。缺值存空值加 `blank`，不補零；負值照存（WTI 2020-04-20）。
- **版本（`vintage`）**：抓到這個值的台北日。值與狀態都沒變的不新增列；值改了以抓取日新增一列、舊列不動（`revised`）。同一天兩份不同的檔，以後讀的為準、改那一天的列（`same_day_changed`）；比已存版本舊的檔不改任何列（`older_than_stored`）。**回補當天的 `vintage` 是回補日、涵蓋全部歷史：回補日以前不是 point-in-time**（兩個來源都只給最新版，看不到之前公布的值與修正）。本單不進排程，之後要累積版本時另開單。研究要取「T 日當時知道的值」時，取 `available_date ≤ T` 的列裡 `vintage` 最大的一列。
- **可得日**（`available_date`，收盤後才可用；規則名在 `available_rule`）：
  - `eia_wednesday_release`：D 日的值在 D 之後的第一個週三（美東，檔內的 Release Date）發布，台北已是週三深夜或週四凌晨，所以取**那個週三之後的第一個上市交易日**（通常是週四）。EIA 因美國假日延到週四發布的週不另算，這幾週早一個交易日（見限制）。
  - `dgbas_after_10th_next_month`：資料月 M 的指數取 **M 次月 10 日之後（不含 10 日）的第一個上市交易日**（保守；主計總處的發布行事曆沒查到，規則不改）。
  - `after_revision`：值改了的新版本，取上面的規則日與「`vintage` 之後的第一個上市交易日」較晚者。
  - 交易日：研究 DB 有日 K 時用日 K（2004-02-11 起），否則用已存的官方行事曆（`io_tables.session_after`）；都不知道時留空、計入 `pending_available`，之後的執行（`--reapply`，不送請求）補上，不新增列。研究 DB 的日 K 從 2004-02-11 起、日 K 往後最多找 30 天，所以 **EIA 到約 2004-01-07、進口物價到 2003-12 的期間 `available_date` 一直是空的**（EIA 2004-01-08～2004-02-10 與進口物價 2004-01 是 2004-02-11）。
- **輸出**：一個 JSON：`requests`、`requested`、`stored`、`same_sha256`、`reused_today`、`reapplied`、`failed`、`files`（每檔的 `raw_payload_id`、`file_sha256`、`release_date`、寫入計數與 `series`）、`observations`、`inserted`／`revised`／`unchanged`／`same_day_changed`／`older_than_stored`／`changed`、`dated`、`pending_available`、`aborted`、`waited_seconds`、`request_log`、`duration_seconds`。`success` exit 0，`partial`（有檔失敗、被停）與 `refused`（含參數錯誤、缺表）exit 2。

**原物料產品列的對照表**：[`tools/research/commodity_io_map.json`](../../tools/research/commodity_io_map.json)（研究設定，和 `io_sector_map.json` 同一處），由統籌 review。

- 產業關聯表兩版產品列各一份：`annual_52_products`（95～104 年年表的 `transactions_purchaser` 與 100 年基本表的 `transactions_purchaser_52`）、`annual_63_products`（106 年起年表的 `supply`、`use_purchaser` 與 105、110 年基本表的 `*_63`）。每份列出全部產品列，每一列只能在 `mapped`（對到的序列與權重、理由）、`unmapped`（附理由）或 `other_rows`（不是原物料、共用一個理由）其中一處。
- 對法（#1555 回報第 1.4 節）：舊表 `05` 礦產、新表 `05` 礦產品 → `TWD:27能源礦產品`；舊表 `15`、新表 `14` 石油及煤製品 → `TWD:原油`；舊表 `16` 化學材料、新表 `15` 化學材料及肥料 → `TWD:29有機化學產品`；舊表 `22` 鋼鐵 → `TWD:72鋼鐵`；舊表 `23` 其他金屬 → `TWD:74銅及其製品`、`TWD:76鋁及其製品` 各半；**新表 `21` 基本金屬 → 72 鋼鐵 0.5、74 銅 0.25、76 鋁 0.25**（舊表兩列各一半的同一套權重，換表時訊號定義不跳動；固定約定，不是產值比例）。農林漁牧 `01`～`04` 在 `unmapped`（RM1 只看能源與工業原料）。
- 一列的價格變化是各序列對數變化的加權和，權重為正、和為 1；只用新台幣計價的進口物價（EIA、美元計價不進主訊號，留作敏感度檢查）。`worker.commodity_prices.load_io_map` 讀取時檢查每列只出現一次、涵蓋全部產品列、有理由、權重和為 1、序列在 `series` 裡，`test_commodity_prices` 另查原物料產品列的涵蓋。
- 產業的成本訊號（直接投入係數、門檻、N 個月、換表）由登記那一輪寫死，不在本表。

**限制**（RM1 登記時要處理；#1555 回報第 1.4 節）：
- **不是 point-in-time**：回補日以前的值都是最新版（見版本）。另外，**新的期間一律用規則日、不看 `vintage`**：日後重抓時，主計總處新增或改名的項目（新的 `series_code` 帶整段歷史）、或 EIA 補上的舊日期，新列的 `available_date` 會早於抓到的日子。要累積版本的那張單要處理（例如該檔已有較早版本時，取規則日與 `vintage` 之後第一個交易日的較晚者）；本單只跑一次，程式不改。
- **一版表用約 3 年**：年表的可得日落後 2～3 年，2013～2014 用 2010 年表的結構、2023～2024 用 2020 年表的結構。
- **新表 `21` 分不開鋼和銅、鋁**：2017 年起的表把鋼鐵與其他金屬合成一列，對照表用固定權重（上面），實際的投入組成不同的產業會被平均掉。
- **進口報價代表國內採購是近似**：國內煉油、國內鋼廠的產品也用同一個進口指數代表。
- **規格與基期**：進口物價的基期換算後整個序列都會變（下次換基期時會是全部列都 `revised`）。
- **EIA 假日週早一個交易日**：遇到美國假日，EIA 延到週四（美東）發布，已是台北週五凌晨；規則日仍是台北週四，這幾週的 `available_date` 比實際早一個收盤，「`available_date` 那天收盤後已知」不成立。研究若是 T 收盤後算、T+1 開盤成交，不受影響（T+1 開盤前已公布）；在 T 收盤成交的研究要自己避開這幾週。規則不改（#1559 範圍第 3 項）。

**研究 DB 的回補**（`init-db` 只在研究 DB 落後 head 時跑，見[回補怎麼跑](#回補怎麼跑)）：

```bash
# IMG＝含 #1559 的 backend image（master build）；R 同「跑一批」。研究 volume 同時只有一個寫入者：先 docker ps
# 要連網（www.eia.gov、ws.dgbas.gov.tw）；不在台北 21:15～23:30 起跑（程式也會在那段時間與偶數整點前後 10 分鐘暫停請求）
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run --rm --name research-1559-commodity "${R[@]}" "$IMG" \
  python -B -m worker.cli commodity-prices backfill > commodity_prices.json
# 冪等：同一天第二次跑 0 個請求、寫入 0 列；隔天再跑 5 個請求，檔案沒變時 same_sha256 5、寫入 0 列
```

**試跑**（台北 2026-12-12 15:18～15:19，暫存 DB（schema 到 0079，從研究 DB 唯讀抄 TWSE 交易日與官方行事曆），真實檔案；請求紀錄與計數在 `evidence/1559/`）：
- 6 個請求（`www.eia.gov` 3、`ws.dgbas.gov.tw` 3，都是 200；新台幣檔的表名寫「新臺幣」，第一次解析失敗沒存，修正後重抓 1 次）。raw 5 份。
- 97,187 列：EIA 24,455（WTI 9,561、Brent 9,147、Henry Hub 5,747）、進口物價 72,732（新台幣、美元各 66 項 × 551 月，含開始前的空白月）。
- 第二、三次跑 0 個請求、`changed` 0。
- 起訖、筆數、空白日與負值和 #1555 回報第 1.1 節一致（[#1559 回報 7647298563](https://github.com/YiCheng0608/stock-lab/issues/1559#issuecomment-7647298563)）。

**研究 DB 的實跑**（台北 2026-12-12 16:48～17:25，image `t1559-research:df2aaecd`（master `df2aaecd`），研究 DB `0077_user_settings` → `0079_commodity_prices`；同時只有 `research-1522-fetch` 在跑（不寫 DB）；[回報 7649153522](https://github.com/YiCheng0608/stock-lab/issues/1559#issuecomment-7649153522)、[統籌核對 7649399050](https://github.com/YiCheng0608/stock-lab/issues/1559#issuecomment-7649399050)；請求紀錄、計數與腳本在 `evidence/1559/`）：
- **`init-db`**（`--network none`）：16:48:30～17:22:58，34 分 28 秒，`0078_patent_grants` 的空表一起建。
- **回補**：17:23:13～17:24:05（程式計 45 秒），5 個請求都是 200，`inserted` 97,187（EIA 24,455、進口物價 72,732）。5 份 raw 的 `file_sha256` 和試跑逐檔相同。
- **第二次跑**（同一天，`--network none`）：0 個請求（`reused_today` 5）、`changed` 0、寫入 0 列。
- **AC-2 的交易內重放**（`evidence/1559/q/replay.py`，[決定 7648066886](https://github.com/YiCheng0608/stock-lab/issues/1559#issuecomment-7648066886)）：把 `dgbas_pr0302a1m` 一格的值改掉、當成隔天抓到的檔呼叫 `write_file`，`revised` 1、`inserted` 0，交易內只多 1 列（`after_revision`）、`dgbas_import_price` 原有 72,732 列不動；rollback 後新連線查 `commodity_prices`、`raw_payloads`、`ingestion_runs` 的列數與 `max(id)` 和該格，都和重放前相同（研究 DB 沒有留下任何改動）。
- **版本**：全部列的 `vintage` 都是 2026-12-12（回補日），以前的值**不是 point-in-time**（見版本與限制）。
- **可得日**：`pending_available` 44,474 個觀測（EIA 8,042、進口物價 36,432），都是 2004-03 以前的期間；2004-03 起沒有留空的。起訖、筆數、空白日、負值、66 項的起月與缺月、8 個抽樣的可得日，和試跑逐項相同。
- **磁碟**：DB 增量約 31 MB（`dbstat`：表 22.1 MB、唯一鍵 7.3 MB、`available_date` 索引 1.5 MB）；raw 5 份 `.gz` 共 1.5 MB（`raw/eia/2026/12/12/`、`raw/dgbas/2026/12/12/`）。
- **manifest**：同一天第二次跑沿用同一列 `ingestion_runs`（`commodity_prices:<檔>:<日期>`），`records` 與計數被改寫成第二次的值（`records` 0）；第一次跑的計數要讀那次的輸出（研究 volume 的 `logs/1559-backfill.json`，複本在 `evidence/1559/out/research_backfill.json`）。

**核對用的 SQL**（DB 以唯讀開）：

```sql
-- 各序列的起訖、有值筆數、空白筆數、版本數與可得日的範圍
select source, series_code, min(period), max(period),
       sum(value_status = 'value') values_, sum(value_status = 'blank') blanks,
       count(distinct vintage) vintages, min(available_date), max(available_date)
from commodity_prices group by 1, 2 order by 1, 2;
-- 每次執行每個檔的寫入計數
select request_key, status, records, json_extract(sl_json(metadata_json), '$.inserted'),
       json_extract(sl_json(metadata_json), '$.revised'),
       json_extract(sl_json(metadata_json), '$.stored')  -- 0：檔案 sha256 和上一份相同，沒有另存 raw
from ingestion_runs where run_type = 'commodity_prices' order by id;
```

## 產業月數列與國家 ETF（#1776）

給「產業訂單意外向上」（#1314 第 50 項）與「海外曝險」（第 73 項）兩個假設用。來源、端點與授權見 DATA_SOURCES「[外銷訂單與工業生產指數](../DATA_SOURCES.md#外銷訂單與工業生產指數)」「[財政部進出口貿易統計](../DATA_SOURCES.md#財政部進出口貿易統計)」：**只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo**。**正式 DB 只有 0085 建的兩張空表**，不寫入、不進排程。

**兩張表**：

- `industry_macro_monthly`：一個來源、一個數列、一個月、一個版本一列。欄位 `source`、`series_code`、`series_name`、`unit`、`period`（`YYYY-MM`）、`value`、`value_status`（`value`／`blank`）、`vintage`（抓取的台北日）、`available_date`、`available_rule`、`endpoint`、`raw_payload_id`、`collected_at`；唯一鍵（`source`、`series_code`、`period`、`vintage`）。沒有數值的格存空值加 `blank`，不補零；來源寫 0 就存 0，只有一個例外：`goods:礦產品`、`overseas:礦產品` 在 2014-04 以前的 0 存空值加 `blank`（見下面的限制）。

| `source` | `series_code` | 內容 | 數列 × 起訖 |
| --- | --- | --- | --- |
| `moea_export_orders` | `total:USD`、`total:TWD` | 外銷訂單總額（百萬美元、新臺幣億元） | 2，1984-01～2026-11 |
| 同上 | `goods:<貨品>` | 11 類貨品（百萬美元） | 11，同上 |
| 同上 | `area:<地區>` | 6 個地區與總計（百萬美元） | 7，同上 |
| 同上 | `overseas:<貨品>` | 海外生產比（％） | 13，1999-01～2026-11 |
| `moea_industrial_production` | `ip:<行業代碼>` | 工業生產指數（110 年＝100） | 236，1982-01～2026-10（9 個起點較晚；`ip:2421` 來源缺 1983～1985） |
| `mof_trade` | `exports:<貨品>`、`imports:<貨品>` | 出口 24 欄、進口 20 欄（百萬美元） | 44，2001-01～2026-11 |
| 同上 | `exports:hs:01`～`21`、`imports:hs:01`～`21`、`…:hs:total` | HS 21 類與總計（千美元） | 44，同上 |

- `country_etf_daily`：EWY、FXI、EWJ、EWH、SPY 的日線，一檔一個美股交易日一列：`open`、`high`、`low`、`close`、`adj_close`、`volume`（來源給 0 的存空值）、`available_date`、`source=finmind_us_stock`、`raw_payload_id`。
  - **為什麼另建表**：`instruments`＋`market_bars` 是指數頁、早報、名單與 `us-collect` 都在讀的表，也沒有地方放「只給研究」的標記；另建表後那些程式連表名都沒有，由 `test_industry_macro` 掃 `backend/app`、`backend/worker` 擋。
  - **算報酬用 `adj_close` 的比值**（含配息與分割），不用 `close`。`adj_close` 在每次配息後整段歷史都會改，所以重抓時原地改寫，不留版本。
  - **選哪幾檔**：EWY、FXI、EWJ 由 Issue 指定；另兩檔照 `xbrl_investees` 的列數（2013～2025 年第四季，扣掉台灣與租稅天堂代碼）選最高的香港（17,635 列）與美國（14,607 列）（[決定 7967159297](https://github.com/YiCheng0608/stock-lab/issues/1776#issuecomment-7967159297)）。

**可得日**：研究在 T 日只能讀 `available_date <= T` 的列，用 `worker.industry_macro.visible_macro(db, T)`（每個月取其中 `vintage` 最新的）與 `visible_etf(db, T, 代號)`。規則日當天都不算：

| `available_rule` | 可得日 |
| --- | --- |
| `moea_after_next_month_end` | 外銷訂單、海外生產比、工業生產的 2～11 月資料：次月最後一天之後的第一個上市交易日 |
| `moea_january_after_10_march` | 同上三種的 1 月資料：3 月 10 日之後的第一個上市交易日 |
| `moea_december_after_10_february` | 同上三種的 12 月資料：2 月 10 日之後的第一個上市交易日 |
| `mof_after_15th_next_month` | 財政部 2～12 月資料：次月 15 日之後的第一個上市交易日 |
| `mof_january_after_february_end` | 財政部 1 月資料：2 月最後一天之後的第一個上市交易日 |
| `session_after_us_close` | ETF 的 D 日：D 之後的第一個上市交易日（美股收盤是台北隔天清晨，當天開盤前已知） |
| `first_research_session` | 規則日早於研究 DB 第一個交易日的：記成那個交易日（2004-02-11），所以條件只要寫 `available_date <= T` |
| `after_revision` | 值改了的新版本，或已有較早版本之後才出現的月份：規則日與「`vintage` 之後的第一個上市交易日」取較晚的 |

交易日先看研究 DB 的日 K，之後用已存的官方行事曆；都不知道時留空，再跑一次 `apply` 會補上，不加列。

**貨品對產業**：[`export_order_sector_map.json`](../../tools/research/export_order_sector_map.json) 把 11 類貨品對到產業關聯表的部門，再經 `io_sector_map.json` 到產業代碼。`load_goods_map` 重算覆蓋率並和檔案寫的核對。

- 完全對到 13 個：03、05、06、10、11、12、21、24、25、26、27、28、31。
- 部分對到 3 個：04（0.67，缺成衣）、22（0.5，缺醫療器材所在的其他製造業）、23（0.33，缺電力與燃氣）。
- 一個部門有兩類貨品時（例如電腦電子有資訊與通信、光學器材）只列出貨品，不給權重；怎麼合併由登記那一輪寫死。

**限制**（登記時要處理）：

- **值是修正後的，不是當時公布的**：來源只給最新版，第一個 `vintage` 以前都不是 point-in-time。可得日只管「那個月應該已經公布」，不管「當時公布的就是這個數字」。修正會把公布之後才知道的資訊加進來，用它算的「意外」比當時能算的更準，所以**結果可能偏好**（高估訊號的效果）；工業生產指數換基期與行業重編也會改寫整段歷史。登記時要把它列為限制，結果只在邊緣時不能當成有效。
- **可得日是推定的規則，不是逐月查證的公布日**：寧可晚用，多數月份比實際公布晚約一週，12 月與 1 月資料晚更多。只抽查過 [DATA_SOURCES 那張表](../DATA_SOURCES.md#外銷訂單與工業生產指數)的月份，查到的都早於可得日；其他月份沒有逐一核對，不能當成保證。
- **EWH 與 FXI 重疊**：在香港的被投資公司很多是轉往大陸的控股或貿易公司，EWH 不等於營運地的市場；兩檔也有相近的成分。第 73 項登記時要先定怎麼處理。
- 越南（4,826 列）、新加坡（4,733 列）沒有收。投資地點不是營收地點。
- **礦產品只能從 2014-04 用起**：來源在這之前每個月都寫 0（外銷訂單 1984-01～2014-03 共 363 個月，海外生產比 1999-01～2014-03 共 183 個月），2014-04 直接是 1,378 百萬美元與 1.78％，所以那些 0 是沒有單獨公布，不是沒有訂單。它是產業 23 唯一對到的貨品，產業 23 的年增最早從 2015-04 算起。來源以後補了非 0 的值就照存。
- **`ip:2649` 在 1982-01～1998-12 有 204 個月是 0**：來源沒有說明是真的沒有生產還是沒有調查，照來源存 0；要用這個數列的研究先查清楚。
- 紡織品的貨品範圍是否含成衣沒有查到，所以 04 只算部分對到。

**跑法**（研究 DB 同時只有一個寫入者；寫入前由統籌放行）：

```bash
# IMG＝含 #1776 的 backend image；R 同「跑一批」
docker run --rm --name research-1776-fetch "${R[@]}" "$IMG" python -B -m worker.cli industry-macro fetch
docker run --rm --network none "${R[@]}" "$IMG" python -B -m worker.cli init-db   # 研究 DB 已在 head 時不跑
docker run --rm --name research-1776-apply --network none --memory 2g "${R[@]}" "$IMG" \
  python -B -m worker.cli industry-macro apply > industry_macro.json
```

**抓取與試跑**（台北 2026-12-23 04:51～04:53 抓 23 個檔，都是 200，共 14 MB；試跑寫進暫存 DB，交易日與行事曆唯讀抄自研究 DB）：`apply` 寫入 203,735 列（月數列 167,443、ETF 36,292），15 秒；第二次 0 列。每個數列的列數、起訖與值和 CSV 另寫一支程式逐格比對，全部相同。ETF 五檔互相比對沒有缺日，都到 2026-12-21。**研究 DB 已寫入**（2026-12-23，[回報 7969407672](https://github.com/YiCheng0608/stock-lab/issues/1776#issuecomment-7969407672)）：第一次 203,735 列，第二次 0 列。

**核對用的 SQL**（DB 以唯讀開）：

```sql
select source, series_code, count(*), min(period), max(period), sum(value is null),
       count(distinct vintage), min(available_date), max(available_date)
from industry_macro_monthly group by 1, 2 order by 1, 2;
select symbol, count(*), min(trading_date), max(trading_date), sum(volume is null)
from country_etf_daily group by 1;
```

## 研究 DB 瘦身（#1442）

研究 DB 從約 27.4 GB 降到約 18 GB（[#1442](https://github.com/YiCheng0608/stock-lab/issues/1442)；各表、各索引的大小與誰在用見 [#1434 AC-4](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573691691) 第 3 項；使用者同意見 #1 [7574022768](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7574022768) 第 5 題）。四件事，前兩件跟著程式走，後兩件在研究 volume 上各做一次：

1. **重複索引**：migration `0071_drop_redundant_indexes` 刪 53 個被同表另一個索引涵蓋的索引（[SETUP](SETUP.md#資料庫migration-與-readiness)），研究 DB 照常 `init-db` 升到 head 就刪了；正式 DB 跟著部署刪。容器的 SQLite 開了 `SECURE_DELETE`，`DROP INDEX` 釋放的頁要先寫零，研究 DB 上這個 migration 是一個 transaction、WAL 約長到 1.8 GB：研究 volume 要留 2 GB 以上再跑；記下 `init-db` 的秒數，就是 #1442 AC-1 的研究 DB 實刪秒數。
2. **`data_quality` 的 `instrument` 列只記狀態變化**：collect 只在一檔的狀態（`status`、`missing_fields`、`source`）和它前一列不同時寫新列，同一天重跑改那一列（`pipeline._record_instrument_quality`）。補收較早的日子（daily 的 catchup）或重跑某天而改了那天的狀態時，若之後已收過的日子沒有自己的列，就在下一個已收的日子補一列、帶改之前的狀態，之後的日子讀到的和以前相同。讀的人都取「某日以前最新一列」（`app.decision`、個股頁），結果不變；個股頁的清單改名「查看狀態變化紀錄」，列的是狀態改變的那幾天，不再是最近 5 天（#1442 決定 [7582909947](https://github.com/YiCheng0608/stock-lab/issues/1442#issuecomment-7582909947)）。
3. **一次性刪列**：`worker.cli research-slim`，下面這節。
4. **`VACUUM INTO` 換檔**：刪列與刪索引只把頁放進 freelist，檔案不會變小；換檔見[下一節](#vacuum-into-換檔1442)。

### 一次性刪列（`research-slim`）

[`worker.research_slim`](../../backend/worker/research_slim.py) 刪研究工具不讀、可以重建的列（研究工具不讀的表見 `tools/research/synthetic_history.py` 的 `EMPTY`）：

| 表 | 刪什麼 | 留什麼 |
| --- | --- | --- |
| `data_quality` | `entity_type=instrument` 裡，狀態和同一檔前一列相同的列 | 每檔第一列與每個狀態改變的那天（和第 2 點新寫法的結果相同）；其他 `entity_type` 全部不動 |
| `signal_evaluations`、`technical_features`、`technical_indicators` | 全部的列 | 表與索引 |
| `signals` | `signal_key` 不是 `backtest-` 開頭的訊號，連同指向它的 `signal_settlements`、`strategy_levels` | 回測的訊號（`backtest-<run_id>-…`，研究報告讀的那些）；被 `daily_candidates`、`tracking_plans` 參照的訊號（輸出的 `signals_kept_referenced` 列各留幾筆，那兩張表不動） |

- **只在研究 DB**：DB 旁沒有 `research-db.json`（`purpose=research_history`）就 `refused`、exit 2，不持有維護模式；起跑時持有研究 volume 的維護模式（另一個作業持有時 exit 75），台北 21:15～23:30 不起跑。`--dry-run` 只數，不寫、不持有維護模式。
- **分批**：每批（`--batch-size`，預設 50,000 列；`data_quality` 每批 200 檔；一句 SQL 最多 500 個 id）一個 commit，接著 `PRAGMA wal_checkpoint(TRUNCATE)`，WAL 不會長大；中斷後重跑接著刪，重跑一次刪 0 列。外鍵開著，刪到被參照的列時那一批在 commit 前失敗、整批 rollback，命令停下（exit 1），已 commit 的批不受影響；刪之前與最後都對指向 `signals` 的表跑 `foreign_key_check`：刪之前就有的違反（孤兒列）只列在 `existing_foreign_key_violations`，最後多出來的才算 `failed`、exit 1。
- **暫時索引**：外鍵開著時刪一筆訊號要查每張指向它的表；`daily_candidates.signal_id` 沒有索引，每刪一筆就掃整張表（#1442 review：3 萬筆訊號、3 萬列 `daily_candidates` 約 116 秒，有索引 0.25 秒）。所以刪訊號前，指向 `signals` 而沒有索引以它開頭的欄先建 `tmp_1442_<表>_<欄>`，刪完就刪掉；中斷留下的也會在重跑時刪掉。`--dry-run` 的 `before` 列出 `referring_rows`（各表列數）與 `temporary_indexes`。研究工具讀 `signal_settlements` 的地方都限 `backtest-<run_id>-%`（`backtest_research.py`、`exit_research.py`、`regime_report.py`、`research_report.py`），刪非回測訊號的 settlement 不影響研究結果（#1442 統籌核對）。
- **輸出**：一個 JSON，`before`（刪前的列數與預計刪的數）、`deleted`（各表實刪）、`after`、`temporary_indexes`、`existing_foreign_key_violations` 與 `foreign_key_violations`（各為筆數與前 20 列）、`seconds`；進度每批一行 JSON 寫 stderr。
- **先存基準**（#1442 AC-4 的對照，`research-slim` 之前做；研究 DB 沒有備份，刪掉的列回不來，沒有基準就驗不了「刪列不影響研究結果」）：在研究 DB 上跑 `feature_evidence` 與一個已登記的 round（最新一輪，命令照 [策略證據](../spec/evidence.md) 該輪的登記），輸出存到 `/data/logs/1442-baseline/`，各記命令全文與 `sha256sum`。換檔後的冒煙測試（[`VACUUM INTO` 換檔](#vacuum-into-換檔1442) 第 6 步）和這份比。

```bash
# 換值：IMG＝含 #1442 的 backend image。研究 volume 同時只有一個寫入者：先 docker ps，沒有 research-* 在跑
# 研究 DB 要先在 head（init-db 會刪 0071 的索引）；不在台北 21:15～23:30 起跑；基準先存好（上一點）
MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" sh -c \
  'mkdir -p /data/logs/1442-baseline && python -B tools/research/feature_evidence.py --db /data/stock.db \
     --out /data/logs/1442-baseline/fe > /data/logs/1442-baseline/fe.log 2>&1'
# 已登記的 round：同樣 --out 到 /data/logs/1442-baseline/round<N>（命令記在 Issue）
MSYS_NO_PATHCONV=1 docker run --rm --network none -v stock-lab-research:/data "$IMG" \
  python -B -m worker.cli research-slim --dry-run
MSYS_NO_PATHCONV=1 docker run -d --name research-slim --network none -v stock-lab-research:/data "$IMG" \
  sh -c 'python -B -m worker.cli research-slim > /data/logs/research-slim.json 2> /data/logs/research-slim.err'
tail -n 3 /data/logs/research-slim.err   # 在 docker exec 或另一個掛同一 volume 的容器裡看
```

**要在研究 DB 上用 API 或回測前，先重建**：

| 要用 | 先跑 | 重建什麼 |
| --- | --- | --- |
| 研究工具（`tools/research/*`、`feature_evidence.py`、登記的 round） | 不用 | 它們不讀這些表；回測報告讀的 `backtest-<run_id>` 訊號與它們的 settlement 都留著 |
| `backtest`（canonical 或研究的 `backtest_research.py`） | 不用 | 每次回測開頭重算它用到的 `technical_features`，訊號、evaluation、settlement 寫在自己的 `backtest-<run_id>-` 命名空間 |
| API（個股頁、行動頁、技術指標） | `indicators --rebuild` → `analyze` → `evaluate --force` → `strategy-levels` | `technical_indicators` 全歷史；最新官方日的 `technical_features` 與訊號（`analyze`）；訊號的 `signal_evaluations` 與 `signal_settlements`（`evaluate --force`）；最新訊號日的 `strategy_levels`（`strategy-levels`，預設最新訊號日，舊日期加 `--date`）。`analyze` 要最新一筆官方 collect run 是 success（[現有 worker CLI](CLI.md#現有-worker-cli)） |

命令前綴同上（`docker run --rm --network none -v stock-lab-research:/data "$IMG" python -B -m worker.cli …`）。歷史日期的訊號不會回來：`analyze` 只算最新官方日，要看舊日期的訊號改跑 `backtest`。

### `VACUUM INTO` 換檔（#1442）

`VACUUM INTO` 把有資料的頁照順序寫成一個新檔，原檔不動；新檔驗過才換。研究 DB 沒有備份（#1 6880114734），所以新檔驗過之前舊檔不動，舊檔留到研究工具冒煙測試通過才刪。

1. **前提**：
   - `research-slim` 已 `success`，研究 DB 在 head。
   - 研究 volume 沒有寫入者：`docker ps` 沒有 `research-*`；開維護模式（手動的 `on`，`off` 之前回補與回測都拒絕起跑）。
   - VM 可用空間大於新檔大小再加 2 GB：新檔約是 `(page_count - freelist_count) × page_size`（下面第 2 步印出），#1434 估約 18 GB。不夠就停，在 Issue 提問，不刪任何東西。
   - 不在台北 21:30～23:30 與偶數整點前後 10 分鐘起跑；跑的期間不 build image、不部署。

   ```bash
   # 換值：IMG＝含 #1865 的 backend image（第 2、4 步用讀研究 DB 的入口）
   R=(--rm --network none -v stock-lab-research:/data "$IMG")
   MSYS_NO_PATHCONV=1 docker run "${R[@]}" python -B -m worker.cli maintenance on --reason "#1442 VACUUM INTO" --data-dir /data
   MSYS_NO_PATHCONV=1 docker run "${R[@]}" df -h /data
   ```

2. **換檔前記數**：每張表的列數、`alembic_version`、大小，寫到 `/data/logs/vacuum-before.json`（約 10 分鐘，整表 `count(*)`）。

   ```bash
   MSYS_NO_PATHCONV=1 docker run -i "${R[@]}" python -B tools/research/read_db.py --py - <<'PY'
   import json
   tables = [r[0] for r in con.execute("select name from sqlite_master where type = ? order by name", ("table",))]
   page = {k: con.execute(f"pragma {k}").fetchone()[0] for k in ("page_size", "page_count", "freelist_count")}
   out = {"alembic_version": [r[0] for r in con.execute("select version_num from alembic_version")],
          "pages": page, "estimate_bytes": (page["page_count"] - page["freelist_count"]) * page["page_size"],
          "rows": {t: con.execute(f"select count(*) from \"{t}\"").fetchone()[0] for t in tables}}
   json.dump(out, open("/data/logs/vacuum-before.json", "w"), indent=1)
   print(json.dumps({k: out[k] for k in ("alembic_version", "pages", "estimate_bytes")}))
   PY
   ```

3. **寫新檔**：`VACUUM INTO` 到研究 volume 的 `/data/stock.vacuum.db`（新檔已存在時 SQLite 拒絕，不覆寫）。用 `docker run -d`，日誌寫 `/data/logs/`。

   ```bash
   MSYS_NO_PATHCONV=1 docker run -d --name research-vacuum --network none -v stock-lab-research:/data "$IMG" \
     sh -c 'python -B -c "
   import sqlite3, time
   t = time.monotonic()
   sqlite3.connect(\"/data/stock.db\").execute(\"VACUUM INTO \x27/data/stock.vacuum.db\x27\")
   print(round(time.monotonic() - t, 1))" > /data/logs/vacuum.out 2> /data/logs/vacuum.err'
   ```

4. **驗新檔**（三項都要過，否則刪掉新檔、舊檔不動，在 Issue 回報）：
   - `PRAGMA quick_check` 是 `ok`；
   - `alembic_version` 和第 2 步相同；
   - 每張表的列數和 `vacuum-before.json` 相同（原始資料表、`ingestion_runs`、`news_items` 也在裡面），`freelist_count` 是 0。

   ```bash
   MSYS_NO_PATHCONV=1 docker run -i "${R[@]}" python -B tools/research/read_db.py --db /data/stock.vacuum.db --py - <<'PY'
   import json
   before = json.load(open("/data/logs/vacuum-before.json"))
   rows = {t: con.execute(f"select count(*) from \"{t}\"").fetchone()[0] for t in before["rows"]}
   print(json.dumps({"quick_check": con.execute("pragma quick_check").fetchone()[0],
     "alembic_same": [r[0] for r in con.execute("select version_num from alembic_version")] == before["alembic_version"],
     "rows_differ": {t: (before["rows"][t], n) for t, n in rows.items() if n != before["rows"][t]},
     "freelist_count": con.execute("pragma freelist_count").fetchone()[0]}))
   PY
   ```

5. **換檔**：舊檔改名留著，新檔改成 `stock.db`。改名前確認沒有 `stock.db-wal`（有就是還有連線沒關，先停）。

   ```bash
   MSYS_NO_PATHCONV=1 docker run "${R[@]}" sh -c 'test ! -e /data/stock.db-wal && mv /data/stock.db /data/stock.pre-1442.db && mv /data/stock.vacuum.db /data/stock.db && ls -l /data/stock*.db && df -h /data'
   MSYS_NO_PATHCONV=1 docker run "${R[@]}" python -B -m worker.cli maintenance off --reason "#1442 VACUUM INTO done" --data-dir /data
   ```

6. **冒煙測試**：換檔後用和[先存基準](#一次性刪列research-slim)相同的命令跑 `feature_evidence` 與同一個 round，`--out` 改到 `/data/logs/1442-after/`；報告內容和 `/data/logs/1442-baseline/` 相同（不含產生時間與耗時），才算過（#1442 AC-4）。
7. **刪舊檔**：第 6 步通過、統籌在 Issue 確認後才 `rm /data/stock.pre-1442.db`，刪完 `df -h /data` 讀回。沒通過就把兩個檔名換回來（舊檔原封不動），在 Issue 回報。

## 研究 DB 的 JSON 壓縮（#1736）

照 [CLI「啟用與轉換」](CLI.md#啟用與轉換)把既有的 11 欄轉成壓縮格式（[#1736](https://github.com/YiCheng0608/stock-lab/issues/1736)），2026-12-23 做完，研究 DB 現在是階段 2。和 CLI 的一般步驟不同的地方：

- **空出來的頁只來自階段 1**：`ingestion_runs`、`group_daily_scores`、`group_daily_score_archive` 的 JSON 大多存在溢位頁，壓縮後整頁空出來，之後任何表都能用。階段 2 的表每列本來就小，變短後的空間留在原頁內，別的表用不到，`freelist_count` 幾乎不增加，要 [`VACUUM INTO`](#vacuum-into-換檔1442) 才拿得回來；好處只在之後寫入的列比較短。所以工具印的 `saved_bytes` 不等於空出的頁。
- **轉換用 `synchronous=NORMAL`**：原工具每列一次 commit，每次都等 fsync，約慢 10 倍。包裝程式只在連線上加 `PRAGMA synchronous=NORMAL`，逐列比對與讀回仍是原工具做。程序被中斷時已提交的列都在，重跑同一句就接完；斷電可能少掉最後幾筆提交，那些列還是原文，也是重跑即可（斷電沒有實測）。
- **備份用串流**：[`copy_db.py`](../../tools/ops/copy_db.py) 要先寫一份未壓縮的副本，研究 DB 放不下。沒有寫入者、`-wal` 是 0 bytes 時主檔就是完整的 DB，直接串流給主機的 `zstd`：先確認 `quick_check` 是 `ok`；管線開 `set -o pipefail`；來源與解壓後的 SHA-256 要相同；來源的大小、mtime、`-wal` 前後不變。VM 放不下新舊兩份時，從備份還原要先移走原主檔，所以一般回退走下一點，不用備份。
- **停用與回退**：照 [CLI「停用與回退」](CLI.md#停用與回退)：`--set-stage 0 --apply` → 11 張表各跑 `--restore --apply` → 從頭跑不帶 `--apply` 的 `--restore`，每張表都要 `changed=0`、`done=true` → `quick_check` 與主要查詢。#1615 在正式 DB 的副本上演練過，內容和轉換前一致（[7948462097](https://github.com/YiCheng0608/stock-lab/issues/1615#issuecomment-7948462097)）。

2026-12-23 的結果（v1.2.141 的工具；`quick_check`、各表筆數與內容、本文的 10 句查詢前後一致）：

| | 轉換前 | 階段 1 後 | 階段 2 後 |
| --- | ---: | ---: | ---: |
| 主檔 bytes | 17,074,429,952 | 17,074,450,432 | 17,074,450,432 |
| `freelist_count`（每頁 4,096 bytes） | 6 | 85,894 | 86,410 |
| JSON 省下 bytes（累計） | 0 | 385,544,987 | 1,019,983,930 |

轉了 1,830,827 列，轉換本身 466 秒；連同備份與前後檢查共 68 分鐘。

## 研究工具的耗時與記憶體

`explore_research` 與 `trade_research` 的探索段要讀到 2019-12-31 以前的全部歷史，每個假設、每個工具版本只能跑一次，所以耗時與記憶體不能在研究 DB 上試。[#752](https://github.com/YiCheng0608/stock-lab/issues/752) 用一份**合成的長歷史 DB** 量（量測方式是統籌決定 [6885225362](https://github.com/YiCheng0608/stock-lab/issues/752#issuecomment-6885225362)）。

### 合成 DB

[`tools/research/synthetic_history.py`](../../tools/research/synthetic_history.py) 只讀正式 DB 的唯讀副本（[取正式 DB 的唯讀副本](LOCAL.md#取正式-db-的唯讀副本)），寫一份新的 `stock.db`：

- **日曆**：`--start`（預設 2004-02-11）～2024-09-27 的每個平日都當成交易日，不讀任何真實的歷史交易日。一年約 261 天，比真實的約 245 天多。2024-09-30 以後是副本原樣。
- **平移**：副本 2024-09-30 起的個股交易日當一塊，從 2024-09-27 往回一塊接一塊鋪。日線（所有類型）、籌碼、融資名單、除權息照同一張日期對照表；月營收以整塊的月數平移，季報以整年平移，MOPS 重大訊息以它的日曆天為一塊。接縫的價格會跳，報酬沒有意義，只能拿來量耗時與記憶體。
- **下市股**：`--delisted`（預設 1,000）檔現有股票的複本，代號 `X0001`…，每 33 檔一檔 `transferred`、其他 `delisted`；各自截來源的合成列 2～8 年，在 2024-09-27 以前結束。
- 研究工具不讀的表（`synthetic_history.EMPTY`）建成空表。
- `stock.db` 旁寫 `synthetic-db.json`（`purpose` 是 `synthetic_scale`），**不寫**研究標記 `research-db.json`，所以研究工具的驗證段 CLI 會拒絕它。
- 拒絕（exit 2，什麼都不寫）：來源是正式 DB（路徑在 `stock-lab-data` 或 `STOCK_DATA_DIR` 底下，或是正式檔的 hard link）、輸出目錄已有 `research-db.json` 或 `stock.db`、輸出在正式資料目錄底下。

```bash
# 換值：D＝正式副本目錄；IMG＝任務 image。大 SQLite 放 volume（bind mount 讀寫慢約 7 倍），新 volume 先 chown 1000
docker volume create task-<issue>_src; docker volume create task-<issue>_synth
MSYS_NO_PATHCONV=1 docker run --rm --network none -u 0 -v task-<issue>_src:/src -v "$D":/in:ro "$IMG" \
  sh -c 'cp /in/stock.db /src/stock.db && chown -R 1000:1000 /src'
MSYS_NO_PATHCONV=1 docker run --rm --network none -u 0 -v task-<issue>_synth:/synth "$IMG" chown -R 1000:1000 /synth
MSYS_NO_PATHCONV=1 docker run -d --name t<issue>-gen --network none --memory 1g --memory-swap 1g --oom-score-adj 1000 \
  -v task-<issue>_src:/src:ro -v task-<issue>_synth:/synth "$IMG" \
  sh -c 'python -B tools/research/synthetic_history.py --src /src/stock.db --out /synth/full > /synth/gen.json 2> /synth/gen.err'
```

2026-11-13 的副本（3.7 GB）產生 2004-02-11 起的全量：12.7 GB，9.4 分鐘（`--memory 1g`）；個股日線 1,434 萬列、籌碼 1,411 萬列、重大訊息 170 萬則，每天約 2,116 檔 `stock`／`ipo`（真實的檔數較少，所以下面的數字是上界）。

### 實測

2026-11-15 在合成全量 DB 上量，每次都和 #702 的回補容器（`--memory 3g`）同時跑，回補一直沒有被 OOM 殺掉。容器是 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，每個工具、每一段都跑全部登記的假設；驗證段由量測 harness 直接呼叫 `run_validation`，讓全部假設都當成通過，連已用段一起跑（最壞情況）。表中的「峰值」是工具的 `peak_memory_gb`，也就是程序的峰值 RSS。cgroup 的 `memory.peak` 含 SQLite 讀檔的 page cache，可以回收，每次都頂到 4 GiB，不拿來判斷。

| 工具 | 段 | 讀的 bar 數 | 改前（#752 之前） | 改後 |
| --- | --- | --- | --- | --- |
| `explore_research` | 探索段（1990～2019-12-31） | 894 萬 | 載入 86 秒時 OOM（推估約 5.3 GB） | 1,221 秒，3.27 GB |
| `explore_research` | `--coverage-only` | 894 萬 | 沒有量（同一個載入，會 OOM） | 497 秒，2.57 GB |
| `explore_research` | 驗證段＋已用段 | 370 萬＋201 萬 | 992 秒，2.99 GB | 864 秒，1.87 GB |
| `trade_research` | 探索段（2012-12-01～2019-12-31） | 407 萬 | 436 秒，2.61 GB | 399 秒，1.34 GB |
| `trade_research` | 驗證段＋已用段 | 370 萬＋201 萬 | 659 秒，3.15 GB | 588 秒，1.95 GB |
| `round6_research` | 探索段（1990～2019-12-31，W1～W4） | 880 萬 | — | 753 秒，3.14 GB |
| `round6_research` | 驗證段＋已用段（兩段都從 1990 讀） | 1,136 萬＋1,234 萬 | 載入已用段時 OOM（`9384d7f1`，驗證段已到 3.38 GB） | 1,037 秒，3.85 GB |

`round6_research` 那兩列是 PR #905 review 在 2026-11-21 量的（同一份合成全量 DB 重產，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，沒有和回補同時跑）；「改前」是驗證段的資料沒放掉就載入已用段的 `9384d7f1`，「改後」是放掉之後（[第 2 步的工具](../spec/evidence.md#第-2-步的工具)本工具那段）。

改前的規模縮放（`explore_research` 探索段）：5 年（310 萬根）609 秒、1.86 GB；10 年（590 萬根）1,149 秒、3.51 GB。

**改了什麼**（[#752](https://github.com/YiCheng0608/stock-lab/issues/752) 決定 [6886660983](https://github.com/YiCheng0608/stock-lab/issues/752#issuecomment-6886660983)）：`portfolio_research.load_market` 不再先把全部日線建成 `Bar` 物件。它用 `research_report.benchmark_bars` 逐檔讀，這和 `benchmark_universe` 是同一條 SQL，只是在游標上依 id 分組；每檔建好 `Series` 與 `raw` 就丟掉那一檔的 `Bar`。`raw` 改成 `array`（停牌是 0／1），同一天的 bar 共用一個 `date` 物件。輸出逐位元組相同（`backend/tests/test_research_load_identical.py`），`VERSION` 與 `definitions_sha256` 不變。

**推估回補後的真實規模**：上市櫃每天約 1,150 檔（2004）到 1,700 檔（2019），`explore_research` 探索段約 550～600 萬根。照上表依 bar 數換算，約 2.1 GB、約 15 分鐘。`round6_research` 三段都從 1990 讀：研究 DB（2026-11-21）到 2019-12-31、2024-09-27、2026-11-13 的 `stock`／`ipo` 日線約 499 萬、701 萬、799 萬根（已扣排除清單），照上表換算探索段約 1.8 GB、驗證段＋已用段約 2.5 GB（峰值在已用段），比 `explore_research` 探索段大；其他各段都比 `explore_research` 探索段小。

**`model_research`（#1297，AV1、AV2）**：日線不放掉（K＝20 的模擬、AV2 的標的與 H2、X4 的名單都要讀，#1297 [決定 7446101422](https://github.com/YiCheng0608/stock-lab/issues/1297#issuecomment-7446101422) 第 2 點），另外多一份 2014-12-26 起的 19 個特徵面板（float32）。

- **`--coverage-only` 實測**（2026-12-06，研究 DB 副本到 2026-11-13，容器 `--memory 3g`，[AC-1 回報](https://github.com/YiCheng0608/stock-lab/issues/1297#issuecomment-7445800188)）：1,302 秒（載入 597 秒；建面板 639 秒，2014-12-26～2019-12-30 約 1,240 個交易日；AV2 三次重訓 18.7 秒），峰值 1.70 GB（載入後 1.59 GB），日線 4,989,543 根。
- **算法**（**推論**）：載入的秒數與峰值照日線根數等比例放大（探索段 499 萬根；驗證段讀到 2024-09-27 約 701 萬根、已用段讀到 2026-11-13 約 799 萬根，見上面的「推估回補後的真實規模」）；建面板的秒數與面板的記憶體（探索段 0.11 GB）照面板的交易日數放大；AV2 的標的與每日的 XᵀX 再加約 0.1 GB；模擬與重訓（每次重訓再讀一遍樣本算殘差）另加幾分鐘。
- **探索段估計**：約 25～30 分鐘，峰值約 1.8～2 GB。
- **驗證段估計**：載入約 840 秒、峰值約 2.2 GB；面板 2014-12-26～2024-09-26 約 2,400 個交易日，建面板約 1,240 秒、約 0.2 GB；8 次重訓（2017～2024）與模擬約 5 分鐘。合計約 40 分鐘、峰值約 2.5 GB。
- **驗證段通過時接著跑已用段**（先放掉驗證段的資料）：載入約 960 秒、峰值約 2.55 GB；面板到 2026-11-12 約 2,950 個交易日，約 1,520 秒、約 0.26 GB；合計約 45 分鐘、峰值約 2.9 GB。驗證段＋已用段一次跑完約 85 分鐘。
- 驗證段要用 4g 還是 3g，等探索段通過、核准驗證段的 `決定：` 再定（同一則決定第 3 點）；照上面的估計，3g 只剩約 0.1 GB 的餘裕（**推論**）。

**`round37_research`（#1339、#1343，AX1）的 `--coverage-only` 實測**（研究 DB，日線到 2026-11-13，容器 `--memory 3g --memory-swap 3g --oom-score-adj 1000`，沒有和回補同時跑）：

- 第 1 版（2026-12-07，[#1339 回報 7472359052](https://github.com/YiCheng0608/stock-lab/issues/1339#issuecomment-7472359052)）：698 秒（載入 662 秒，其中 panel 640 秒），峰值 1.44 GB，日線 4,989,543 根。
- 第 2 版（2026-12-07，panel 以 `capital_reduction=True` 讀，[#1343](https://github.com/YiCheng0608/stock-lab/issues/1343)）：809 秒（載入 769 秒，其中 panel 753 秒；AX1 覆蓋 40.1 秒），峰值 1.44 GB。還原多讀 `trading_halts` 415 列，峰值不變。panel 從 640 秒變 753 秒（多 113 秒、18%）；是還原造成的還是單次量測的起伏，沒有拆開量。

**`round58_research`（#1606，BX1～BX4）的 `--coverage-only` 實測**（2026-12-18，head `1bffd324`，改名前叫 `short_pool_compare`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，[#1606 回報 7833039247](https://github.com/YiCheng0608/stock-lab/issues/1606#issuecomment-7833039247)）：356.7 秒，峰值 0.80 GB；探索段名單日 1,242 個（2014-12-05～2019-12-30）。探索段的數字等跑完再補。

**`entry_compare`（#1842）的實測**（2026-12-24，head `59bd4216`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、兩個池）：1,604 秒（載入 206 秒、重建名單 1,205 秒、四格合計 190 秒），峰值 1.36 GB。第 2 次 1,408 秒，峰值相同。

**`momentum_baseline`（#1875）的實測**（2026-12-25，head `e65f65c3`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、兩個池、K＝5／10／20）：1,011 秒（載入 188 秒、動能名單 37 秒、12 格合計 785 秒），峰值 1.37 GB。第 2 次 1,010 秒，峰值相同。

**只數筆數時**（#1934，2026-12-27，同一組 36 格，每格只模擬一次、日線報價記在記憶體、12 格分 2 個程序）：205 秒（載入 173 秒、第一格 7 秒、其餘約 25 秒），主程序峰值 1.36 GB。第 2 次 207 秒。

**`momentum_gap`（#1896）的實測**（2026-12-25，head `8fbfc02d`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、兩個池、K＝5／10／20）：1,110 秒（載入 353 秒、名單與母體 72 秒、12 格合計 684 秒），峰值 1.85 GB。第 2 次 1,003 秒，峰值相同。

**`rank_ablation`（#1905）的實測**（2026-12-26，head `43cb72e4`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，`--jobs 3`，探索段＋已用段、兩個池、K＝5／10／20）：約 14.5 分鐘（載入 167 秒、重建名次 389 秒、12 格 281 秒），程序記憶體合計峰值約 2.15 GB（每 20 秒取樣，不含檔案快取）。第 2 次約 14.7 分鐘。`--ranks` 不分程序 1,297 秒，峰值 1.36 GB。

**`trade_timing`（#1909）的實測**（2026-12-26，head `909a3713`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、兩個池）：306 秒（載入 170 秒、四格合計 135 秒），峰值 1.40 GB。第 2 次 301 秒，峰值相同。

**`simple_baselines`（#1917）的實測**（2026-12-26，head `62db957e`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，`--jobs 3`，探索段＋已用段、兩個池、K＝5／10／20）：486 秒（載入 202 秒、名單 108 秒、12 格與同一批 176 秒），工具記錄的峰值 1.36 GB（只算主程序），整個容器取樣的最高值 1.96 GiB。第 2 次 405 秒，兩個峰值都相同。`--ranks` 362 秒。

**`pool_gap_concentration`（#1926）的實測**（2026-12-27，head `a9febe6f`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--cpus 1 --memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段、短線池、K＝5／10／20）：277 秒（載入 185 秒、名單與盤點 37 秒、同一批 17 秒、逐股貢獻 37 秒），峰值 1.38 GB。第 2 次 242 秒，峰值相同。兩次含容器起停共 539 秒。

**`truncation_audit`（#1930）的實測**（2026-12-27，head `7153cb5b`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，`--jobs 3`，40 個名單日、兩個池）：378 秒（完整側載入加重建 239 秒，截尾側 40 天約 139 秒），主程序峰值 1.36 GB。第 2 次 332 秒，峰值相同。單獨載入一天的截尾側（2019-11-12）15 秒、0.20 GB。

**`list_overlap_ablation`（#1937）的實測**（2026-12-27，head `6b9cd4c1`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--cpus 1 --memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、短線池、K＝5／10／20）：252 秒（載入 190 秒、6 格 27 秒、貢獻與換掉的 35 秒），峰值 1.36 GB。第 2 次 306 秒（載入 236 秒），峰值相同。第 2 次第一次叫起時可用記憶體 4.6 GB，被工具的門檻擋下、沒有讀 DB，28 秒後重新起跑。`--inventory` 不開 DB，幾秒。

**`early_history`（#1950）的實測**（2026-12-28，head `363891df`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，`--jobs 3`，早年段＋探索段、兩個池、K＝5／10／20）：657 秒（載入 216 秒、重建探索段 254 秒、早年段 120 秒、12 格與同一批 67 秒），主程序峰值 1.55 GB。第 2 次 608 秒，峰值相同。`--inventory` 758 秒（早年段多重建一次「不用 FinMind」的名單），峰值相同。

**`strategy_stack`（#1985）的實測**（2026-12-31，head `fe541e74`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--cpus 1 --memory 4g --memory-swap 4g --oom-score-adj 1000`，已用段重跑五個策略、探索段讀存證）：893 秒（載入 H2／X4 81 秒、F2／P2／A1 共用的完整日線 454 秒、五個策略 292 秒、統計 26 秒），峰值 2.58 GB。第 2 次 900 秒，峰值相同。`--inventory` 831 秒（head `9e3404d0`，核准前跑的）。完整日線同時留兩份會頂到 4 GB 被殺，所以三個策略共用一份。

**`zone_history`（#1993）的實測**（2026-12-31，head `5a7cef45`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，`--jobs 3`，已用段 513 個名單日、兩區各 9 個窗）：179 秒（載入 45 秒、重建名單 125 秒、模擬 9 秒），主程序峰值 0.45 GB。第 2 次 155 秒，峰值相同。`--inventory` 不分程序 396 秒（head `f5db3ab9`，重建 321 秒），峰值 0.50 GB。

**`single_unit_cap`（#1997）的實測**（2026-12-31，head `9845f7ee`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、候選池、K＝20）：108 秒（探索段載入與對帳 69 秒、已用段 35 秒、限制後與統計 4 秒），峰值 0.80 GB。第 2 次 99 秒，峰值相同。`--check` 118 秒（含容器起停）。

**`loss_attribution`（#1874）的實測**（2026-12-25，head `549abb4f`，研究 DB 日線到 2026-11-13，研究 volume `:ro`，容器 `--memory 4g --memory-swap 4g --oom-score-adj 1000`，探索段＋已用段、兩個池、K＝5／10／20）：2,382 秒（載入 193 秒、12 格合計 2,188 秒，探索段每格約 4 分鐘、已用段約 2 分鐘），峰值 1.51 GB。第 2 次 2,355 秒，峰值相同。

**`group_hit_rate`（#1833）與 `perf_panel`（#1609）的實測**（2026-12-24，正式 DB 副本 6.1 GB、日線到 2026-12-23，不讀研究 DB，容器 `--memory 4g`，同一個容器依序跑，PR #1847）：`group_hit_rate` 40 秒、峰值 0.20 GB；`perf_panel` 28 秒、峰值 0.21 GB。名單日越多越久。

**建議的跑法**：

- **都可以和回補同時跑**：起跑前在容器裡看 `grep MemAvailable /proc/meminfo` ≥ 5 GiB（看實際用量，不用各容器上限加總；macOS 主機的門檻見 [macos.md「記憶體門檻看容器，不看主機」](platform/macos.md#主機需求)）。合成上界最大是 3.85 GB（`round6_research` 驗證段＋已用段），真實規模最大約 2.9 GB（`model_research` 驗證段＋已用段的估計，見上；其次是 `round6_research` 的約 2.5 GB）。
- **探索段與 `--coverage-only`**：`--memory 4g --memory-swap 4g --oom-score-adj 1000`。這兩種中途被殺不留紀錄檔，可以直接重跑，所以 VM 真的不夠時讓核心先殺它，不殺回補或正式容器。
- **驗證段**：`--memory 4g --memory-swap 4g`，**不加** `--oom-score-adj 1000`。驗證段讀資料前就寫「開始」紀錄，開始後被殺也算跑過一次、不能重跑（[第 2 步的工具](../spec/evidence.md#第-2-步的工具)）。不加時，VM 不夠時核心先殺用量最大的程序：驗證段約 1.9 GB（合成上界），回補約 2.4 GiB，被殺的會是可以從 manifest 接續的回補。`round6_research` 與 `model_research` 的驗證段例外：真實規模約 2.5 GB（`model_research` 接著跑已用段時約 2.9 GB，估計），比回補大，同時跑時被殺的可能是它。跑的期間不 build image、不部署（build 後的 SBOM 掃描約 5 GB）。真的因為技術原因被殺時，照[第 2 步的工具](../spec/evidence.md#第-2-步的工具)驗證段的規則，在 Issue 留言，由統籌處理那一筆紀錄。
- 單次大多不到 25 分鐘；`model_research` 例外（探索段約 25～30 分鐘、驗證段＋已用段約 85 分鐘，見上）。工具本身在台北 21:15～23:30 拒絕起跑，但不會中途停，所以 21:15 前起跑的要在 21:30 前跑完：一般工具 21:00 以後不要開始，`model_research` 的驗證段 19:30 以後不要開始。當晚 daily 成功後[提早放行](COORDINATOR_REFERENCE.md#daily-時段的放行)：容器[掛日誌目錄、帶 `STOCK_RUN_MINUTES`](#回補怎麼跑)，估計能在 22:50 前跑完就可以起跑。
- **可用記憶體的檢查**：`backtest_research.free_memory_gb`（研究工具、`exit_research`、`audit.py` 共用）在 Linux 讀 `/proc/meminfo` 的 `MemAvailable`。#752 之前讀的是 `MemFree`，剛寫完大檔時 page cache 占滿，`MemFree` 只剩 0.6 GB（`MemAvailable` 6.9 GB），工具會誤拒。

## 已知的量

- **`instrument` 資料品質列**：#1442 以前每個 collect 對每個標的寫一列，一個交易日約 2,400 列，補到 2004 年約 1,200 萬列（約 3 GB）；#1442 起只在狀態改變時寫，舊列由 `research-slim` 刪（[研究 DB 瘦身](#研究-db-瘦身1442)）。研究工具不讀這張表。
- **大小**：估計研究 DB 約 14～16 GB、raw 約 8 GB（[#692 AC-1](https://github.com/YiCheng0608/stock-lab/issues/692#issuecomment-6873790108)）。
