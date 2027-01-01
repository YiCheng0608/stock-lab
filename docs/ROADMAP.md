<!-- owns: 產品方向、V2 方向、近期產品里程碑、V1 範圍基線、V1 gate、顯示原則、產品取捨 -->
# 產品路線與能力邊界

本文件管理產品方向及未完成核心，已驗能力見[目前產品能力](CAPABILITIES.md)；版本任務在 GitHub milestone，排序與狀態在 Issues／Projects（入口見[工作手冊](WORKFLOW.md#欄位與唯一來源)）。流程依 [AGENTS](../AGENTS.md)。

## V2 方向

使用者 2026-11-11 核定（雲端 session 的架構檢視後；統籌記入 [#1](https://github.com/YiCheng0608/stock-lab/issues/1) 決策索引）。V1 做到每天產出一份名單；V2 的目標是：**每一檔被選出來的股票都說得出依據，而且依據有歷史數字支持。** 產品定位不變：以資料與情報選出下一個交易日可以考慮進場的股票，並給進場區、停損與目標價位。產品保留進場區、停損、目標價，但只顯示通過驗證的策略的點位（點位必須是登記的假設定義的一部分）；例外有兩個。一是 AI 名單的價位照常顯示，標「AI 推論，未經驗證」與名單日期（使用者 2026-11-28 決定 [#1 7235291788](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235291788)）。二是驗證過之前，現行規則的點位照常顯示、頁面不加研究狀態標示（使用者 2026-11-15 決定 [#1 6880591509](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6880591509)、[6881297699](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6881297699)，統籌定案 [6880927520](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6880927520)、[#721 6881306136](https://github.com/YiCheng0608/stock-lab/issues/721#issuecomment-6881306136)）。月營收、財報等基本面可以成為條件，但每一項都先有證據才納入。什麼算證據、研究怎麼做見[策略證據](spec/evidence.md)。早盤 AI 判讀不能回測（模型已知道過去的走勢），以上線後 60 個交易日的逐日紀錄判定（[對答案](spec/premarket_ai.md#對答案)，#1043）。

| 階段 | 完成後使用者得到什麼 | 內容 | 前提 |
| --- | --- | --- | --- |
| 一、知道現況 | 知道現在這套名單有沒有贏過大盤、每個條件有沒有用 | 候選成績單（上線以來的名單對同日母體與加權指數的事後表現）；特徵證據（現行條件與價量、籌碼、月營收、季報 EPS 各特徵的預測力）。[#619](https://github.com/YiCheng0608/stock-lab/issues/619) | 無 |
| 二、依證據重做選股與進出場 | 名單的排序與進出場規則有數字依據 | 評分改版（權重依證據訂；沒有證據的分項拿掉或只顯示；有證據的特徵加入，升版）；出場規則研究（固定目標一出場對比移動停利與時間出場）；組合層級回測（每天買前 N 檔、持有 K 天的資金曲線對加權指數，含實際成本與漲停買不到）；歷史回補到 5 年以上 | 階段一的結果；歷史回補的範圍與來源由使用者另行決定 |
| 三、把依據做進產品 | 在畫面上看得到每一檔為什麼被選、這套系統最近準不準、買了之後該怎麼辦 | 每檔候選的理由旁標示有無歷史證據；成績單做成頁面、每月更新；持倉管理（續抱、減碼、出場的每日提示） | 階段二 |

### 階段一的成功標準

跑之前固定，看完結果不改（[研究規則](spec/evidence.md#研究規則)第 3 條）。數字出自[候選成績單](spec/evidence.md#兩個問題兩個工具)，t 值是該文件定義的保守值。

| 判定 | 條件 |
| --- | --- |
| 名單有效 | 候選累積至少 60 個交易日；T+20 對同日母體平均的超額報酬 > 0 且 t ≥ 2；對加權指數的超額報酬 > 0；T+5 的超額報酬同號 |
| 排序有效 | 同上的樣本下，總分與之後報酬的每日排序相關平均 > 0 且 t ≥ 2 |
| 方向一致但不顯著 | 超額報酬 > 0 但 t < 2：不下結論，每月重跑累積 |
| 無效 | 至少 60 個交易日後，T+20 對同日母體的超額報酬 ≤ 0 |
| 樣本不足 | 不到 60 個交易日：只記錄，不判定 |

候選名單上線不久（起訖日以成績單報告為準），滿 60 個交易日之前一律是「樣本不足」；早期的依據以特徵證據（2024-09-30 起）為主。

### 結果不如預期時

依序處理，每一步的結果都在 [#1](https://github.com/YiCheng0608/stock-lab/issues/1) 回報：

1. 現行條件裡「沒有證據」或「驗證段反轉」的，提案移除或改為只顯示，由使用者決定。提案不能讓今日名單停產：現行兩條規則就算在長歷史上也沒有優勢，今日名單自 [#1142](https://github.com/YiCheng0608/stock-lab/issues/1142) 起改由 AI 產出（使用者 2026-11-28，[#1 7235291788](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235291788)）；規則名單在背景照算、當對答案的基準。規則的提案只改背景名單，不影響今日名單。
2. 特徵裡有「有證據」的，照階段二用它們重做評分；現行兩條進場規則不是前提，可以整組換掉。
3. 特徵與名單都沒有證據時，停止策略研究並回報使用者。產品改以篩選與紀律為主：首頁維持「今日名單」、不顯示任何預期報酬或勝率，工作轉到出場規則、部位與風險、每日提醒；要不要回補歷史再驗一次由使用者決定。使用者 2026-11-14 決定不停止、回補歷史並繼續找策略，見[現況與方向](#現況與方向2026-11-14)。

### 階段二的先後

1. **出場規則**：不需要新資料，用現有研究回測比較固定目標一、移動停利與時間出場。
2. **組合層級回測**：衡量第 1 項與之後每一項有沒有用的尺。
3. **評分改版**：依階段一的特徵證據。
4. **歷史回補**：前三項的結論在兩年資料上站不穩時才做；範圍與來源由使用者決定。使用者 2026-11-14 決定做，補到各官方來源最早可得（[#692](https://github.com/YiCheng0608/stock-lab/issues/692)）。

### 現況與方向（2026-11-14）

階段一的特徵證據與階段二前三項都跑完了，報告在各 Issue，方法與判定在[策略證據](spec/evidence.md)：

| 項目 | 結果 |
| --- | --- |
| 階段一：特徵證據（[#619](https://github.com/YiCheng0608/stock-lab/issues/619)、[#671](https://github.com/YiCheng0608/stock-lab/issues/671)） | 現行 8 個條件全部「沒有證據」；特徵裡只有「投信近 5 日買超天數」T+5「有證據」 |
| 階段一：候選成績單 | 樣本不足；候選滿 60 個交易日（約 2027 年 1 月中）才判定 |
| 階段二第 1 項：出場規則（[#673](https://github.com/YiCheng0608/stock-lab/issues/673)） | 7 種替代出場 × 兩條規則全部「沒有差異」，出場不改；兩條進場規則扣成本後每筆平均為負 |
| 階段二第 2 項：組合層級回測（[#682](https://github.com/YiCheng0608/stock-lab/issues/682)） | 照名單買前 N 檔、持有 K 天，9 組對母體全部「沒有差異」，沒有一組贏過加權指數 |
| 階段二第 3 項：評分改版研究（[#689](https://github.com/YiCheng0608/stock-lab/issues/689)） | 用有證據的特徵排序，照事先固定的讀法沒有一個排序站得住；產品的評分不改 |

結論是現行兩條進場規則沒有優勢。使用者 2026-11-14 決定不停止策略研究，方向改為**有紀律地找有優勢的策略**（[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6872448519)），取代「結果不如預期時」第 3 步的「停止策略研究」：

1. **前瞻驗證**（[#691](https://github.com/YiCheng0608/stock-lab/issues/691)）：#689 唯一的線索固定成單一假設 H1，工具與參數凍結。H1 成立與否以回補出來、沒被用來挑 H1 的歷史段（2024-09-27 以前，「歷史樣本外」）那一次的判定為準；2026-11-14 以後的新資料照常每月重驗，只當紀錄（使用者 2026-11-14 決定，[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6880114734) 第 3 項，[#721](https://github.com/YiCheng0608/stock-lab/issues/721)）。
2. **歷史回補**（[#692](https://github.com/YiCheng0608/stock-lab/issues/692)）：見上面第 4 項。
3. **新策略探索**（歷史回補後開單）：不再修補現行兩條規則。每個假設在跑之前寫死，在長歷史上分探索與驗證兩段；每個假設在它需要的資料驗收後各跑一次探索、報告都公開，再跑只跑一次的驗證段。歷史上通過就可以提案進產品，由使用者決定；前瞻改成進產品之後的監測，判到明顯輸給母體就提案下架（[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6880114734) 第 2 項，規則見[新策略探索](spec/evidence.md#新策略探索)）。驗證段贏母體但不顯著的記「前瞻觀察」，只累積紀錄、不進產品。候選方向：持有較久、低換手；籌碼加基本面；大型股傾向；事件（月營收公布、重大訊息）。
4. **產品**（[#693](https://github.com/YiCheng0608/stock-lab/issues/693)、[#729](https://github.com/YiCheng0608/stock-lab/issues/729)）：今日名單每天開盤前由 AI 產出，價位是 AI 給、程式核對過的進場區、停損與目標，標「AI 推論，未經驗證」與名單日期，不寫成下單指示（[#1142](https://github.com/YiCheng0608/stock-lab/issues/1142)；產出與存檔見 [AI 名單](spec/ai_list.md)，[#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)）。V1.1 起這份 AI 名單改成持有版 `ai_hold_v1`：約 20 個交易日、綜合趨勢、營收與獲利、族群題材、名單名次與籌碼（[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230)，#1 [決定 7384729572](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7384729572) 第 2 點、母單 [#1223](https://github.com/YiCheng0608/stock-lab/issues/1223)），短線另一份由 [#1231](https://github.com/YiCheng0608/stock-lab/issues/1231) 做，兩份存在同一組表、以 `list_kind` 分；研究狀態不放頁面，留在 Issue（#729 取代 #693 的「現行規則尚無證據」標示）；策略在歷史上通過驗證、使用者同意後才做進產品，它的點位必須是登記的假設定義的一部分（[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6880927520)）。提案與報告第一個列對加權指數的超額，判定仍只比等權母體。今日名單之外並列第二份「主流族群前 20」（使用者 2026-11-15 決定，見下面「已排入」）。

一個策略算有優勢的標準：扣成本後期望值為正，而且探索與驗證兩段都贏過母體；勝率只是參考。「結果不如預期時」第 1 步（沒有證據的現行條件移除或改為只顯示）等候選滿 60 個交易日重跑成績單後再提。階段三裡需要「有證據的策略」的項目（每檔理由旁標示證據、成績單頁面）等策略通過驗證後才做。

### 部位與風險（階段三）

使用者設定每筆願意承擔的損失金額後，候選才顯示建議張數（金額 ÷（進場價 − 停損價），無條件捨去到整張）；沒有設定就不顯示張數（[PRODUCT_SPEC §5](PRODUCT_SPEC.md#5-一檔一張行動摘要與完整交易計畫)）（已做：只在今日名單的 AI 短線、持有兩份，進場價取進場上緣，頁面寫「依每筆風險額度換算 N 張」，[#1508](https://github.com/YiCheng0608/stock-lab/issues/1508)；規則名單與其他名單不換算）。同一天多檔候選屬於同一族群時提示曝險重疊，不把它們當成各自獨立的機會（已做：今日名單的 AI 短線、持有兩份各自標同族群，[#1504](https://github.com/YiCheng0608/stock-lab/issues/1504)）。

### 已排入

- **每日主動通知**（[#728](https://github.com/YiCheng0608/stock-lab/issues/728)，原列在下面的候選方向）：使用者 2026-11-15 選定 Telegram Bot、每個交易日 08:45、內容是今日名單與隔夜美股（[#1 6881270275](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6881270275)），只送使用者自己的對話。
- **開盤前檢查**（[#755](https://github.com/YiCheng0608/stock-lab/issues/755)，原列在下面的候選方向，使用者 2026-11-11 提出）：使用者 2026-11-15 決定做（[#1 6888509471](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6888509471)）。隔夜美股與費半已由 [#681](https://github.com/YiCheng0608/stock-lab/issues/681) 做完；#755 做剩下的部分：每個交易日 08:20 對今日名單的每一檔，列出名單產生之後才收到的新聞與已判讀好的 AI 方向（不另外呼叫 AI），每天存進 `preopen_news_checks`，今日名單頁顯示檢查時點、每列的「隔夜新聞 N」與選中個股的明細（[排程](ops/SCHEDULING.md#scheduler-容器的排程serve)、[UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選)）。時間窗以名單的 `candidate_runs.computed_at` 起算、看新聞收進 DB 的時間（#755 決定 [6888598143](https://github.com/YiCheng0608/stock-lab/issues/755#issuecomment-6888598143)）：daily 讀新聞時 20:00 那輪 news 之後發布的還沒收進來，正式 DB 上每晚有 10～62 則，用發布時間切會漏掉。先只顯示，不改分數、排序與候選門檻；累積之後以成績單比較隔夜有利空與沒有的候選，有差距才讓它影響排序，那是之後的單。Telegram 卡片已加上隔夜新聞則數（[#759](https://github.com/YiCheng0608/stock-lab/issues/759)）。
- **盤中即時通知**（[#801](https://github.com/YiCheng0608/stock-lab/issues/801)，原列在下面的候選方向，使用者 2026-11-15 想要，[#1 6888509471](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6888509471)）：評估在 [#756](https://github.com/YiCheng0608/stock-lab/issues/756)，使用者 2026-11-16 選富果行情 API 的免費方案（[#1 6909629060](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6909629060)、[盤中報價](DATA_SOURCES.md#盤中報價)）。每個交易日 09:00～13:30，今日名單（AI 名單）的股票觸及 AI 進場、停損或目標價，或我的追蹤進行中的計畫觸及它保存的價位時，幾分鐘內傳一則 Telegram；只是通知、不下單，訊息只陳述價位，AI 價位標「AI 推論，未經驗證」（[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)，[排程](ops/SCHEDULING.md#scheduler-容器的排程serve)）。規則照追蹤的口徑：停損與達標只在進場之後才算，跳空不算進場。真實交易日的延遲實測等使用者放好 key（#801 AC-6）。
- **主流族群前 20**（[#768](https://github.com/YiCheng0608/stock-lab/issues/768) 計算與 API → [#769](https://github.com/YiCheng0608/stock-lab/issues/769) 畫面）：使用者 2026-11-15 決定在今日名單之外並列第二份名單，兩份都看一陣子，再決定留哪一份（[#1 6891572797](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6891572797)、統籌的預設 [6891614350](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6891614350)）。起因是主流族群（例如 AI、半導體）短期回檔時，`hot_group_v1` 只看 1、5、20 日，會判它們不熱門；今日名單又只收當天觸發兩條規則的股票。
  - **選法**（`mainstream_v1`，#768 定案 [6892019991](https://github.com/YiCheng0608/stock-lab/issues/768#issuecomment-6892019991)）：官方產業與題材一起排，看族群內成員 240 個交易日報酬的前 ⌈n/3⌉ 檔（至少 3 檔）平均減加權指數，依序取 5 個族群，成員有 80% 以上已在前面選上的族群裡時跳過。再把這 5 個族群的成員全部比 240 日報酬，取前 20，不設族群上限。
  - **不附點位**：這份是篩選，不附進場區、停損、目標，因為點位要是通過驗證的假設的一部分（上面「現況與方向」第 4 項）。當天也在今日名單的，標「今日名單 #n」。
  - **研究**：同一個選法另外登記成第三輪假設 M1（持有 20 日）、M2（持有 60 日）（[#773](https://github.com/YiCheng0608/stock-lab/issues/773)，[策略證據「第三輪：M1、M2」](spec/evidence.md#第三輪m1m2)）。研究只用官方產業，成員取 MOPS 月營收頁的產業分表（[#779](https://github.com/YiCheng0608/stock-lab/issues/779)）；產品的第二份名單含題材，研究的 M1、M2 不含，因為題材沒有歷史成員。判定以前只顯示。
  - **08:45 Telegram**：先不帶這份名單。
- **H2 名單**（[#881](https://github.com/YiCheng0608/stock-lab/issues/881) 計算與 API → [#882](https://github.com/YiCheng0608/stock-lab/issues/882) 畫面）：第一輪 X2 通過探索與驗證兩段，成為 H2（[策略證據「狀態紀錄」](spec/evidence.md#狀態紀錄)）。使用者 2026-11-21 決定 H2 進產品，先只顯示名單（[#1 7044998169](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7044998169)）。
  - **選法**：照凍結的研究定義（`explore_research` 第 2 版 X2），每個交易日從共同口徑母體依「收盤距 240 日最高價」大者先取 20 檔。產品與研究的名單由金樣鎖成逐筆相同；任何簡化都是新的假設，另開單（[排程「H2 名單」](ops/SCHEDULING.md#h2-名單)）。
  - **不附點位**：只有名單、`high_gap_240` 與收盤，不附進場區、停損與目標。當天也在今日名單的帶出名次。
  - **前瞻**：H2 從 2026-11-20 起照常前瞻監測（[#875](https://github.com/YiCheng0608/stock-lab/issues/875)），進產品不改它的判定。
- **X4 名單**（評估 [#1001](https://github.com/YiCheng0608/stock-lab/issues/1001) → [#1014](https://github.com/YiCheng0608/stock-lab/issues/1014) 通用策略名單表、H2 搬進去且行為不變 → [#1016](https://github.com/YiCheng0608/stock-lab/issues/1016) 計算、金樣與 API → [#1019](https://github.com/YiCheng0608/stock-lab/issues/1019) 分頁與 `X4-product` 監測列 → [#1021](https://github.com/YiCheng0608/stock-lab/issues/1021) H2、X4 兩個分頁的「近 60 日入選過」）：第一輪 X4 驗證段判前瞻觀察（[策略證據「狀態紀錄」](spec/evidence.md#狀態紀錄)）。使用者 2026-11-23 決定在今日名單頁加 X4 分頁、標「前瞻觀察（未通過驗證）」，之後通過驗證的策略照同一套接上（[#1 7106346106](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7106346106)）；表與 API 用通用的策略名單表、分頁名稱「盈餘殖利率前 20」、另做「近 60 日入選過」、前瞻監測加 `X4-product`，由統籌照評估建議先做；H2 分頁不對稱標「通過驗證」（[#1 7114503228](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7114503228)，使用者 2026-11-24 定案 [7117291647](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7117291647)）。P2、F2 現在沒有名單，先不放，有名單時統籌另提。
  - **選法**：照凍結的研究定義（`explore_research` 第 2 版 X4），每個交易日從共同口徑母體只取月營收年增與單季 EPS 年增都為正的股票，依「最新一季 EPS × 4 ÷ 未還原收盤」大者先取 20 檔，通過的不到 20 檔就只列那幾檔。產品與研究的名單由金樣鎖成逐筆相同。
  - **不附點位**：只有名單、盈餘殖利率、營收年增、EPS 與收盤，不附進場區、停損與目標。頁面只放「前瞻觀察（未通過驗證）」標籤，不放研究數字與 t。
  - **前瞻**：原本的前瞻觀察列照常；上線日起另加 `X4-product`（已進產品），滿 60 日起照下架條件判。
- **候選池與熱門題材**（評估在 [#1003](https://github.com/YiCheng0608/stock-lab/issues/1003)）：使用者要候選池從「規則選出可以買的」改成「今天值得 AI 看的」，交給早盤 AI 判讀（[#1002](https://github.com/YiCheng0608/stock-lab/issues/1002)），怎麼挑交給統籌（[#1 7107251741](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7107251741)、更正 [7107407625](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7107407625)）。統籌 2026-11-24 照評估的建議決定（[#1 7114503228](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7114503228)、[#1003 7114639094](https://github.com/YiCheng0608/stock-lab/issues/1003#issuecomment-7114639094)）。
  - **用途**：題材熱度與候選池只決定 AI 要看哪些題材與股票，不是買賣訊號。AI 名單只從池裡挑：持有版從候選池（#1142），短線版從[短線池](spec/short_pool.md)（#1229、#1231）。
  - **題材表**：AI 每週提出新題材與成員，附公司官方資料的證據；程式核對證據，統籌 review 後收。新題材從加入當天起生效，不回溯。
  - **上限**：晚上 40 檔，早上最多補 10 檔，同一題材最多 4 檔；三個數都是設定值，#1002 估完 AI 成本後再調。晚上的 40 檔裡保留 12 檔給量增、籌碼、新聞這類市場訊號（層級 5），題材與策略名單共用的名額裡再給 H2、X4 保底 6 檔，用不完的依序讓回；另加「題材熱度上升」來源，熱度名次 5 個交易日內前進至少 5 名、進前 12 名但還不在前 5 名的題材也收成員（`candidate_pool_v2`，[#1222](https://github.com/YiCheng0608/stock-lab/issues/1222)，#1 [決定 7384729572](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7384729572) 第 3 點）。早盤 AI 只判池內的股票，不從池外補股（[#1 7187528140](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7187528140)，更正 #1003 的 Q4）。
  - **討論來源**（論壇、節目）：不加新聞以外的討論來源（使用者 2026-11-24 定案，[#1 7117291647](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7117291647)）；之後要加由使用者另提。
  - **順序**：[#1015](https://github.com/YiCheng0608/stock-lab/issues/1015) 題材表擴充到至少 23 個題材、證據核對工具與每週維護流程 → [#1017](https://github.com/YiCheng0608/stock-lab/issues/1017) 題材熱度 `theme_heat_v1` 與 [#1018](https://github.com/YiCheng0608/stock-lab/issues/1018) 量價共振分群與 AI 命名（兩張都在 #1015 合併後）→ [#1020](https://github.com/YiCheng0608/stock-lab/issues/1020) 候選池 `candidate_pool_v1`（#1017 合併、#1002 結案後）。
- **早盤 AI 判讀**（評估 [#1002](https://github.com/YiCheng0608/stock-lab/issues/1002) → [#1040](https://github.com/YiCheng0608/stock-lab/issues/1040) 台指期夜盤 → [#1041](https://github.com/YiCheng0608/stock-lab/issues/1041) `premarket-ai` job → [#1042](https://github.com/YiCheng0608/stock-lab/issues/1042) Telegram 與今日名單頁的呈現、[#1043](https://github.com/YiCheng0608/stock-lab/issues/1043) 對答案與月報）：使用者 2026-11-23 決定選股改以 AI 判讀為核心（[#1 7107251741](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7107251741)），2026-11-26 選定評估的做法（[#1 7187492081](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7187492081)、[#1002 7118246729](https://github.com/YiCheng0608/stock-lab/issues/1002#issuecomment-7118246729)）。
  - **做法**：每個交易日 08:21 用截止 08:15 的隔夜新聞、美股、台指期夜盤與候選池每檔的價量籌碼、規則價位與產業題材，呼叫一次 [LLM CLI](ops/AGENT_PROVIDERS.md)（sonnet），產出大盤、族群，以及每檔維持、依開盤價重算或暫緩與理由；核對後存檔，存了不改。08:45 的 Telegram 送 AI 名單（推論）。
  - **範圍**：只判候選池內的股票（#1020 上線前用暫代池）。只有今日名單附規則價位與程式重算的價位，其他股票只有方向、動作與理由。寫法是判讀口吻（動作＋「根據……推論……」），不寫成下單指示。
  - **去留**：模型已經知道過去的走勢，不能回測；上線起逐日對答案，每月在 #1 貼累積數字，60 個交易日後由使用者決定去留。新提示詞並行至少 20 個交易日、兩項條件都過才換。`premarket_v1` 改為只記錄、不顯示，照原口徑逐日對答案到 60 日報告（#1142）。
- **以模型組合特徵**（評估 [#1290](https://github.com/YiCheng0608/stock-lab/issues/1290) → [#1296](https://github.com/YiCheng0608/stock-lab/issues/1296) 第三十五輪登記 → [#1297](https://github.com/YiCheng0608/stock-lab/issues/1297) 研究工具，原列在下面的候選方向）：取代人訂的權重。使用者 2026-12-06 決定排入、做成研究輪（[#1 7443605032](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7443605032)）。
  - **做法**：兩個假設，用同一份特徵清單。A 名次等權：每天把各特徵轉成母體內的名次，依事先定的方向等權平均，不學權重。B 依名次的 ridge：從過去的資料學權重、往 0 收，每年重訓。每個特徵的方向都要有公開研究的出處，不用前幾輪的結果挑。不做樹模型、不加第三方套件。
  - **研究規則**：照[新策略探索](spec/evidence.md#新策略探索)先登記、寫死再寫工具，兩個假設都計入比較次數。訊號從 2017-01 起，2015～2016 只當 B 的訓練期。驗證段已被前幾輪用過、之後下市的股票月營收覆蓋偏低，登記時寫成限制。
  - **產品面**：通過的話，預設照 H2、X4 只放名單、不附點位，到時再由使用者決定。

使用者 2026-11-15 決定不做（[#1 6888509471](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6888509471)）：08:45 通知加「我的追蹤觸發」（要的是上面的盤中即時版）、「資料或排程異常」通知、實際交易紀錄。

### 回測與選股驗證的排程

使用者 2026-12-23 交代排入。四項都只出報告，不改正式名單、08:45 通知與既有判定標準；要換由使用者在 [#1](https://github.com/YiCheng0608/stock-lab/issues/1) 決定。

| 順位 | 項目 | 已有的 | 要補的 | 開始條件 |
| --- | --- | --- | --- | --- |
| P0 一 | 60／120 日歷史滾動回測，和前瞻驗證並行 | 滾動基線（[#1604](https://github.com/YiCheng0608/stock-lab/issues/1604)）、持有期網格（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)）；三區向前紀錄從 2026-12-21 起（[#1712](https://github.com/YiCheng0608/stock-lab/issues/1712)）：短線區在 2026-12-28 結束，紀錄停在 2026-12-24（[#1955](https://github.com/YiCheng0608/stock-lab/issues/1955)）；趨勢區在 2026-12-31 併進波段區，紀錄停在同一天（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)，[#1995](https://github.com/YiCheng0608/stock-lab/issues/1995)）；波段區留在研究預覽，照舊每月進 [#699](https://github.com/YiCheng0608/stock-lab/issues/699) | 已完成：互不重疊的窗、獨立樣本與資料缺口（[#1832](https://github.com/YiCheng0608/stock-lab/issues/1832)，[持有期配對比較](spec/backtest_data.md#持有期配對比較)） | 已完成 |
| P0 二 | 同池比較持有 5、10、20 日與現行基準 | 勝率、扣成本含滑價的報酬、最大回撤、成交率（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)）；AI、純量化、量化加 AI 複核的同池比較（[#1608](https://github.com/YiCheng0608/stock-lab/issues/1608)） | 已完成：持有期彼此的配對差（[#1832](https://github.com/YiCheng0608/stock-lab/issues/1832)，[持有期配對比較](spec/backtest_data.md#持有期配對比較)）；規則照 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) | 已完成 |
| P1 三 | 熱門族群命中率、漏選強勢股的原因與追蹤 | 族群覆蓋率與漏選原因的月報（[#1609](https://github.com/YiCheng0608/stock-lab/issues/1609)） | 已完成：熱門排名本身的命中率、每天的漏選追蹤（[#1833](https://github.com/YiCheng0608/stock-lab/issues/1833)，[熱門族群命中率](spec/group_hit_rate.md)）；樣本不足，還不能下結論，每月進 [#699](https://github.com/YiCheng0608/stock-lab/issues/699) | 已完成 |
| P1 四 | V2 進出場、停損停利、資金配置分階段測試 | 出場規則（[#673](https://github.com/YiCheng0608/stock-lab/issues/673)）、組合回測（[#682](https://github.com/YiCheng0608/stock-lab/issues/682)）都沒有差異；張數換算（[#1508](https://github.com/YiCheng0608/stock-lab/issues/1508)） | 計畫與分期（[#1834](https://github.com/YiCheng0608/stock-lab/issues/1834)）；階段 1 只換進場已完成（[#1842](https://github.com/YiCheng0608/stock-lab/issues/1842)，[只換進場](spec/backtest_data.md#只換進場)）；階段 2 停損與目標價四個候選都量不出來，沒有登記（[#1855](https://github.com/YiCheng0608/stock-lab/issues/1855)，[第六十八輪](spec/evidence.md#第六十八輪沒有登記)） | [#1832](https://github.com/YiCheng0608/stock-lab/issues/1832) 結案，而且 [#1827](https://github.com/YiCheng0608/stock-lab/issues/1827) 的結果由使用者定案 |

- **前瞻門檻不降**：獨立推薦要同時符合 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 的四個決策條件，包含凍結後至少 60 個交易日的向前紀錄（最早約 2027 年 3 月下旬）。
- **樣本外只有兩個來源**：登記後只跑一次的驗證段，以及凍結後的向前紀錄。滾動窗是同一段歷史裡的描述，不算。
- **判定標準**：[#1827](https://github.com/YiCheng0608/stock-lab/issues/1827) 量出現行兩段判定很難抓到真的優勢，使用者定案改成兩段合併 t（[#1839](https://github.com/YiCheng0608/stock-lab/issues/1839)），只用在之後登記、而且量測合格的做法；其他照舊（[判定](spec/evidence.md#判定)）。
- **流程 P0：統籌交接精簡**（[#1836](https://github.com/YiCheng0608/stock-lab/issues/1836)，使用者 2026-12-23 指定）：接手後的 context 中位數從約 70K 降到 50K 以下，檢查一項不少；排在 #1832 之後派工。

### 研究續排

上一節做完、[#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 的題目也用完之後的下一批（[#1 決定 8037969129](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8037969129)，2026-12-24）。沿用 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695)、[#1832](https://github.com/YiCheng0608/stock-lab/issues/1832)、[#1833](https://github.com/YiCheng0608/stock-lab/issues/1833)、[#1834](https://github.com/YiCheng0608/stock-lab/issues/1834) 與 [PR #1835](https://github.com/YiCheng0608/stock-lab/pull/1835) 的做法和結論，已經有的不重做；研究單同時最多兩張。

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| P0 一 | 歷史名單的失敗與漏選歸因（[#1874](https://github.com/YiCheng0608/stock-lab/issues/1874)） | 漏選原因的順序（[#1609](https://github.com/YiCheng0608/stock-lab/issues/1609)）、上線後的漏選追蹤（[#1833](https://github.com/YiCheng0608/stock-lab/issues/1833)）、重建好的歷史名單（[#1842](https://github.com/YiCheng0608/stock-lab/issues/1842)） | 已完成：賠錢與漏選都不開單；進場跳空與成本最接近，但占淨損不到事先寫死的 20%（[結果](spec/backtest_data.md#失敗與漏選歸因的結論)） | 已完成 |
| P0 二 | 個股的簡單基準（[#1875](https://github.com/YiCheng0608/stock-lab/issues/1875)） | 同池等權與加權指數（[#1604](https://github.com/YiCheng0608/stock-lab/issues/1604)、[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)、[#1832](https://github.com/YiCheng0608/stock-lab/issues/1832)） | 已完成：短線池分不出現行名單和簡單動能，候選池現行名單較好，但最近一段仍輸加權指數（[結果](spec/backtest_data.md#簡單動能四方比較)） | 已完成 |
| P0 三 | 換手成本與續抱（[#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 132 項） | 新進與續抱分開看（[#1607](https://github.com/YiCheng0608/stock-lab/issues/1607)）、買前 N 檔抱 K 天（[#682](https://github.com/YiCheng0608/stock-lab/issues/682)） | 不做：[#1875](https://github.com/YiCheng0608/stock-lab/issues/1875) 量到的續抱比例，短線池 10.4%／6.8%、候選池 1.4%／0.7%，都不到事先寫死的 20%（[決定 8043881852](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8043881852)） | 不做 |
| P0 四 | 研究題目的去重與失敗紀錄（[#1876](https://github.com/YiCheng0608/stock-lab/issues/1876)） | [research-loop](../.claude/skills/research-loop/SKILL.md) 的找題順序與讓位規則 | 已完成：做過、沒過、不登記的索引（`tools/research/topic_index.py`），題目重複時檢查會失敗 | 已完成 |
| P1 | 市況與族群輪動（[#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 133 項） | 分行情欄（[#1604](https://github.com/YiCheng0608/stock-lab/issues/1604)）、族群命中率（[#1833](https://github.com/YiCheng0608/stock-lab/issues/1833)） | 不做：[#1874](https://github.com/YiCheng0608/stock-lab/issues/1874) 的產業那一塊每一格平均都是賺的，不是虧損來源（[結果](spec/backtest_data.md#失敗與漏選歸因的結論)） | 不做 |

上面五項都有結論之後，再收四項（#1 [決定 8058380788](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8058380788)、[更正 8058472256](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8058472256)，2026-12-25）。只評估，不登記假設：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 從績效缺口找外部文獻（[#1895](https://github.com/YiCheng0608/stock-lab/issues/1895)） | [research-loop](../.claude/skills/research-loop/SKILL.md) 的五處找題、文獻異象清單對照（[#1580](https://github.com/YiCheng0608/stock-lab/issues/1580)、[#1581](https://github.com/YiCheng0608/stock-lab/issues/1581)） | 已完成：0 個候選；16 次搜尋、篩選 82 篇、細讀 4 篇，沒有一篇符合全部條件，何時可以再搜見 [research-loop](../.claude/skills/research-loop/SKILL.md) 第 6 處 | 已完成 |
| 二 | 短線名單和簡單動能的差距，是樣本不夠還是策略弱（[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896)） | 四方比較（[#1875](https://github.com/YiCheng0608/stock-lab/issues/1875)）、檢定力（[#1827](https://github.com/YiCheng0608/stock-lab/issues/1827)） | 已完成：兩個池都分不出來，以現有波動短線池約要 24 年、候選池約 421 年的歷史才分得出每筆 0.34 個百分點（[結果](spec/backtest_data.md#動能差距的結論)） | 已完成 |
| 三 | 60 日前瞻門檻能不能被歷史驗證取代（[#1897](https://github.com/YiCheng0608/stock-lab/issues/1897)） | [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 的四個決策條件 | 已完成：不能取代，沒有乾淨的歷史樣本，建議保留 60 日（[結果](spec/evidence.md#60-日前瞻門檻)、[提案 8060960592](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8060960592)）；要換由使用者決定 | 已完成 |
| 四 | 流動門檻以外、買得到也賣得掉的機會（[#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 137 項） | 漏選歸因（[#1874](https://github.com/YiCheng0608/stock-lab/issues/1874)） | 不做：[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896) 的鄰近帶，門檻外減門檻內每筆，短線池 −0.03／−0.07、候選池 +0.13／−0.22 個百分點，不到事先寫死的兩段都 ≥ +0.34；不代表門檻外沒有機會（[決定 8059766451](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8059766451)） | 不做 |

四項也都有結論之後，再收三項（#1 [決定 8073312329](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8073312329)，2026-12-26）。只列不判，不登記假設：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 現行名次的拆解：前 5 名贏同池的部分來自哪個來源或 5 日報酬（[#1905](https://github.com/YiCheng0608/stock-lab/issues/1905)） | 篩池、排序、成交、成本四塊（[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896)）、持有期網格（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)） | 已完成：短線池四項都沒有夠大的作用；候選池只有「近 240 日高點」分得出作用，和 H2 是同一個機制，而且前 5 名贏不贏同池仍分不出來；探索段同一批持有 10、20 日比 5 日好的部分，大多是省下的成本（[結果](spec/backtest_data.md#名次拆解的結論)） | 已完成 |
| 二 | 模型與交易方式各做一次有預算的找題（[#1906](https://github.com/YiCheng0608/stock-lab/issues/1906)） | 文獻搜尋（[#1895](https://github.com/YiCheng0608/stock-lab/issues/1895)）、模型評估（[#1290](https://github.com/YiCheng0608/stock-lab/issues/1290)） | 已完成：兩個方向都停搜，0 個候選；何時可以再搜見 [research-loop](../.claude/skills/research-loop/SKILL.md) 第 6 處 | 已完成 |
| 三 | 現行名單的買賣時點（[#1909](https://github.com/YiCheng0608/stock-lab/issues/1909)，由 #1906 的盤點帶出，[決定 8073927681](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8073927681)） | 持有期網格（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)）、只換進場（[#1842](https://github.com/YiCheng0608/stock-lab/issues/1842)） | 已完成：不建議改買賣時點；下一根開盤賣的差每年都是正的，但探索段每筆平均 0.31、0.32 個百分點，不到事先寫死的 0.34，同池也有類似的差（[結果](spec/backtest_data.md#買賣時點的結論)） | 已完成 |

- **先不做：每天從實際推薦、漏選與排錯產生假說**。同一版 AI 名單滿 60 個已到期的名單日再開「AI 名單的判錯清單」，每月一次；從它來的假說只能用之後的紀錄或還沒用過的歷史驗證。

這三項也有結論之後，再收三項（#1 [決定 8092256133](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8092256133)，2026-12-26）。同時最多兩張，先結案的那張一結案就接第三項：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 從零另定的短線選股模型，第一步只到能不能登記（[#1916](https://github.com/YiCheng0608/stock-lab/issues/1916)） | 模型組合 AV1、AV2（[#1296](https://github.com/YiCheng0608/stock-lab/issues/1296)、[#1310](https://github.com/YiCheng0608/stock-lab/issues/1310)）、模型文獻（[#1906](https://github.com/YiCheng0608/stock-lab/issues/1906)） | 已完成：0 個候選、不登記；沒看到只做多、持有約 5 日、扣成本後的效果量，兩段都過的機率無法估計，不代表短線模型沒有用（[結果](spec/evidence.md#第六十九輪沒有登記)） | 已完成 |
| 一 | 簡單規則基準（[#1917](https://github.com/YiCheng0608/stock-lab/issues/1917)） | 簡單動能四方比較（[#1875](https://github.com/YiCheng0608/stock-lab/issues/1875)）、動能差距（[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896)） | 已完成：加 5 日反轉與 60 日低波動；短線池持有 5 日，現行前 5 名和這兩條的差扣成本後都分不出來，方向也分不出，也不能說一樣好（[結果](spec/backtest_data.md#簡單規則基準的結論)） | 已完成 |
| 二 | 市場條件決定整份名單空手，只算量不量得出來（[#1921](https://github.com/YiCheng0608/stock-lab/issues/1921)） | 指數條件沒有登記（[#1821](https://github.com/YiCheng0608/stock-lab/issues/1821)），用第 2 版判定重算仍然不夠（[#1852](https://github.com/YiCheng0608/stock-lab/issues/1852)） | 已完成：持有 5 日、真實 IR 1.0 時，台指期、費半、加權指數三個條件都量不出來，兩段都過的機率 0.11～0.13%，低於事先寫死的 20%；不登記，不代表空手沒有用（[結果](spec/evidence.md#整份名單空手量不量得出來)） | 已完成 |

這三項也有結論之後，再收一項（#1 [決定 8100723158](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8100723158)，2026-12-27）。照[研究規則](spec/evidence.md#研究規則)第 9 條「探索性回測」做，做完就停，不自動接下一題：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 短線池前 5 名對同池的差集中在幾檔（[#1926](https://github.com/YiCheng0608/stock-lab/issues/1926)） | 現行名次的拆解（[#1905](https://github.com/YiCheng0608/stock-lab/issues/1905)）、同一批的每筆報酬（[#1917](https://github.com/YiCheng0608/stock-lab/issues/1917)） | 已完成：沿用現表，之後的同池比較不附逐股敏感度表；持有 5 日的集中度高於每日隨機、沒有高於連續持有的隨機，分不出是連續選同一檔還是真的集中，不判策略（[結果](spec/backtest_data.md#貢獻集中度的結論)） | 已完成 |

這一項也有結論之後，再收一項（#1 [決定 8113355168](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8113355168)，2026-12-27）。稽核歷史比較用的名單，不讀報酬：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 歷史重建名單的截尾一致性稽核（[#1930](https://github.com/YiCheng0608/stock-lab/issues/1930)） | 每天重建的名單（[#1604](https://github.com/YiCheng0608/stock-lab/issues/1604)） | 已完成：歷史比較照常引用，不修重建。抽查的 40 天，兩個池的池成員與前 5 名和只留當天以前資料的重建完全相同；候選池有 4 天在來源或前 5 名以外的名次不同，是之後的還原係數改變了最後一位元。其餘日子沒有查，不等於沒有前視；CI 測試擋之後的改動（[結果](spec/backtest_data.md#截尾稽核的結論)） | 已完成 |

這一項也有結論之後，再收一項（#1 [決定 8117907800](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8117907800)，2026-12-27）。照[研究規則](spec/evidence.md#研究規則)第 9 條做，兩刀併成一張單：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 短線前 5 名裡，前一個名單日已在榜的（續榜）、同一天也在候選池前 5 名的（雙榜），讓名單變好還是變差（[#1937](https://github.com/YiCheng0608/stock-lab/issues/1937)） | 現行名次的拆解（[#1905](https://github.com/YiCheng0608/stock-lab/issues/1905)）、候選池持有 20 日的新進與續抱（[#1607](https://github.com/YiCheng0608/stock-lab/issues/1607)） | 已完成：不從這兩刀找改進，名單與報告不分列。拿掉任何一群，持有 5 日的探索段都可以排除每日 0.068 個百分點以上的差；已用段單獨看分不出來，沒有達到否決條件（[結果](spec/backtest_data.md#續榜與雙榜的結論)） | 已完成 |

這一項也有結論之後，再收一項（#1 [決定 8127723317](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8127723317)，2026-12-28）。照[研究規則](spec/evidence.md#研究規則)第 9 條做，用現行定義沒讀過的歷史先看，不等向前紀錄：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 兩個池的現行前 5 名在早年歷史（短線池 2012-05、候選池 2013-02 起，到 2014-12）有沒有賺、有沒有贏同池（[#1950](https://github.com/YiCheng0608/stock-lab/issues/1950)） | 上櫃三大法人早年（[#1755](https://github.com/YiCheng0608/stock-lab/issues/1755)）、動能差距（[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896)）、60 日前瞻門檻（[#1897](https://github.com/YiCheng0608/stock-lab/issues/1897)） | 已完成：兩個池對同池都分不出來。短線池持有 5 日，平均是負的（每日 −0.038 個百分點，校正後 −0.101～+0.025），不支持決策條件第 4 點；候選池持有 20 日，平均為正（+0.015，−0.023～+0.053），但早年漲跌幅 7%，等於少一個選股來源。三區的決策條件不變。使用者決定（[#1 決定 8133724328](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8133724328)）：短線區現在結束，定案不獨立推薦（[#1955](https://github.com/YiCheng0608/stock-lab/issues/1955)）；波段區照原計畫累積 60 個交易日，不用這段歷史代替（[結果](spec/backtest_data.md#早年段的結論)）；等 60 日這一點之後改了，見下面 #1993 | 已完成 |

這一項也有結論之後，再收一項（#1314 [決定 8231425291](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8231425291)，2026-12-31）。照[研究規則](spec/evidence.md#研究規則)第 9 條做，只列不判：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 多個策略疊加，勝率會不會變高：五個策略等權並列，以及同一檔同時被別的策略持有或選到（[#1985](https://github.com/YiCheng0608/stock-lab/issues/1985)） | 組合 C1 的歷史段（[#1316](https://github.com/YiCheng0608/stock-lab/issues/1316)）、五個策略的前瞻紀錄 | 已完成：並列不提案，C1 照舊只當前瞻紀錄。20 日勝率比五個的平均高，探索段 +10.32 個百分點，已用段 +4.84，沒到事先定的 5，區間也含 0；而且只是和母體的差距比較穩，不是賺比較多，也不是比較不會跌。共振分不出來（探索段 +1.22、已用段 −1.67，區間都含 0）（[結果](spec/backtest_data.md#多策略疊加的結論)） | 已完成 |

這一項也有結論之後，再收一項（[#1 決定 8248590933](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8248590933)，2026-12-31）。照[研究規則](spec/evidence.md#研究規則)第 9 條做，只列不判：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 趨勢（抱 10 日）、波段（抱 20 日）兩區不等未來 60 天，用歷史看該併區、留在研究預覽或不做（[#1993](https://github.com/YiCheng0608/stock-lab/issues/1993)） | 三區預覽的凍結規則（[#1707](https://github.com/YiCheng0608/stock-lab/issues/1707)）、持有期網格（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)） | 已完成：照事先寫死的表，趨勢區落在併區（去重前和波段區的重疊，最近 60 個名單日 67.3%、整個已用段 77.5%，都 > 50%；每筆淨期望 −1.39%、−0.66%），波段區落在留在研究預覽（+1.81%、+2.65%；但整段的最大回撤比同池深 6.46 點，兩段不完全一致）。60 天只有約 3～6 個獨立樣本，又是看過的歷史，不能當成策略有效的證據。使用者選 A（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)）：趨勢區併進波段區、不再單獨列，波段區留在研究預覽（[#1995](https://github.com/YiCheng0608/stock-lab/issues/1995)）（[結果](spec/backtest_data.md#歷史回測)） | 已完成 |

這一項也有結論之後，再收一項（#1314 [決定 8256210542](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8256210542)，2026-12-31）。照[研究規則](spec/evidence.md#研究規則)第 9 條做，只列不判：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 波段區（候選池前 5 名，抱 20 日）同一檔手上最多 1 份，重複入選的由下一名遞補（[#1997](https://github.com/YiCheng0608/stock-lab/issues/1997)） | 持有期網格（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)）、兩區的歷史回測（[#1993](https://github.com/YiCheng0608/stock-lab/issues/1993)） | 已完成：不做，波段區照舊。回撤淺約 2.8 點、每日波動低 15.02%／13.71%，但報酬變差：探索段每日少 0.034 個百分點，95% 區間整段小於 0；已用段少 0.024，95% 區間含 0（20 日區塊 −0.087～+0.038、60 日區塊 −0.104～+0.055），單獨看分不出來（[結果](spec/backtest_data.md#手上最多-1-份的結論)） | 已完成 |

這一項也有結論之後，再收一項（#1 [決定 8270763259](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8270763259)，2027-01-01）。這一項是初篩：只讀探索段，只提名、不判定：

| 順位 | 項目 | 已有的 | 只補 | 開始條件 |
| --- | --- | --- | --- | --- |
| 一 | 第一批歷史初篩：同樣買 20 檔，H2 的名單改成三榜輪流取，或用營收、估值、法人當排除條件（[#2004](https://github.com/YiCheng0608/stock-lab/issues/2004)） | 多策略疊加（[#1985](https://github.com/YiCheng0608/stock-lab/issues/1985)）、H2／X4／F2 的凍結定義 | 已完成：提名「拿掉月營收年增率最低的 5 檔」，每筆比 H2 多 0.56 個百分點（95% 區間 120 日區塊 +0.22～+0.91），其中約 0.21 是遞補的股票本來就比較好。2027-01-01 登記成前瞻觀察（初篩提名），沒有跑過驗證段，從那天起累積紀錄（[#2007](https://github.com/YiCheng0608/stock-lab/issues/2007)，[REV 的登記](spec/evidence.md#rev-的登記)）。其餘三個沒有過線（[結果](spec/backtest_data.md#第一批歷史初篩的結論)） | 已完成 |

十二批都守的規則：

- **用現有歷史資料驗收，不等新行情**：60／120 日窗、持有 5／10／20 日，用當時已知的資料重播，控制窗的重疊與偷看未來；資料有缺口先回補歷史，補不到才列為限制。
- **比較對象**：同資金、同成交條件、同成本與滑價下，比現行名單、簡單動能、同池等權與加權指數。
- **先寫死再看數字**：定義、續做與淘汰的條件都在讀報酬前核准。滾動窗與時間切分只是描述，樣本外的來源照上一節。
- **不改**正式名單、08:45 通知與判定標準；不自動登記假設、不產生參數變形、不重開指數條件（[#1821](https://github.com/YiCheng0608/stock-lab/issues/1821)）。

### 未排入的候選方向

排入前各自先開單評估；要不要做照 [AGENTS「角色」](../AGENTS.md#角色)，由統籌先做、在 #1 留 `決定：`：

- **事件研究**：用已有的重大訊息與月營收公布日，量特定事件之後 5／20 日的超額報酬。後半題「新聞 AI 的方向判讀有沒有用」已量過（[#1871](https://github.com/YiCheng0608/stock-lab/issues/1871)）：量不出來，利多減利空 1 日 +0.10%、5 日 +0.13%，都在雜訊內，不能當新聞評分去留的依據（[結果](spec/evidence.md#新聞-ai-的方向與之後的報酬1871)）。

不做：沒有證據支持的新技術指標或進場條件；更多 AI 生成的說明文字。上面的「主流族群前 20」只排序、不附點位，不算進場條件；使用者是在知道它沒有歷史證據的前提下選擇並列。

### 順序與取捨


- 階段一跑完前不開新的「對現行兩條規則加減條件」的研究單（#318、#546、#567 三輪的差距都在雜訊內；#598 未產出結果，2026-11-12 關單）；這一類研究連續兩輪沒有新的證據就停止並回報（[研究規則](spec/evidence.md#研究規則)）。新策略探索不在此限，照 [research-loop](../.claude/skills/research-loop/SKILL.md) 持續開單。
- 畫面與策略並行。畫面方向為「盤後終端」（使用者 2026-11-11 選定）：圖優先、資訊密、文字少。第 1 步是個股頁 K 線的規則價位線（[#617](https://github.com/YiCheng0608/stock-lab/issues/617)）；第 2 步是今日名單改成左清單（走勢線、價位尺）右圖，並一併改名：主導航「今日可買→今日名單」「觀察中→我的追蹤」「策略說明→策略與成績」，個股頁分頁「圖表與指標→走勢」「法人籌碼→籌碼」「研究條件→進出場」「資料說明→資料來源」；之後是個股頁圖表上移、我的追蹤頁重排、分數與強弱改用圖形、每頁資料日期只標一次。改版與改名同一張單做，同步改 [UI_COPY_SPEC](UI_COPY_SPEC.md)、[DESIGN_SYSTEM](DESIGN_SYSTEM.md) 與 verify 檢查。
- 「今日可買」改名為「今日名單」是因為目前沒有證據支持「可買」；成績單顯示名單穩定贏過同日母體後可以改回。
- 券商分點以免費公開來源不可行（[#548](https://github.com/YiCheng0608/stock-lab/issues/548)：官方逐檔日報表每檔要驗證碼且條款禁止自動化，FinMind 分點資料只限付費會員），維持不做。集保戶股權分散表現階段不收集：開放資料只保留當週、歷史補不回來，要累積數月才能驗證，排在後面（使用者 2026-11-11）。擴充資料來源本身是歡迎的；要不要納入一項資料，看兩件事：對之後的報酬有沒有預測力、現在驗證得了嗎（[策略證據](spec/evidence.md)），不看它多久更新一次。每日資料決定進出場的時機，月營收、季報這類更新慢的資料用來篩選值得看的股票。

## V1 里程碑（M1～M3，已完成）

V1 的建置順序，三個里程碑都已完成（[V1 已完成](#v1-已完成)）；接下來的方向見 [V2 方向](#v2-方向)。

使用流程：**今日（熱門族群、明日候選、重點新聞）→ 族群 → 個股（圖表、指標、進出點、新聞）→ 計畫 → 追蹤回看**。建置優先方向：**M1 全市場每日資料與個股頁 → M2 新聞管線與熱門族群 → M3 進出點、候選清單與追蹤**。統籌在 GitHub 依實際可用依賴選單；三條線可按[資料與功能拆線](WORKFLOW.md#資料與功能拆線)並行。

| 里程碑 | 完成後的使用者操作 | 核心條件 |
| --- | --- | --- |
| M1 全市場資料與個股頁 | 查任一上市／上櫃普通股的日／週 K 線、成交量、MA5／10／20／60／120、MACD、RSI、KD、布林、三大法人 5／20 日淨超與融資變化；資料每日自動更新到最近交易日。 | 官方整批 collector 每日排程跑通並寫入 DB；回補 2～3 年日線；指標每日批次計算為標量；個股頁指標面板可切換；每個數值顯示資料日期與來源。 |
| M2 新聞與熱門族群 | 看國內／國際新聞清單、每則的關聯個股／族群與正負向判讀；看產業／題材兩層熱門族群榜、成員與熱度走勢。 | 新聞排程每日進 DB（來源、時間、標題、摘要、原文連結）；LLM 摘要／關聯／方向判讀分欄保存並標推論；題材表版本化含生效日；hot_group_v1 跨全市場每日計算，產業與題材各算一榜。 |
| M3 進出點、候選與追蹤 | 個股頁看進出點卡（策略、進場區、停損、目標、RR、觸發條件、依據）；今日頁看明日候選 10～20 檔與理由；把候選或個股加入追蹤，每日自動更新觸發／到期／結果並回看。 | 規則式策略每日對全市場評估；評分排序含技術、籌碼、新聞情緒；LLM 說明文字標推論；追蹤計畫保存於 DB 並由排程更新；不宣稱勝率。 |

## V1 已完成

- **驗收**：使用者 2026-11-02 確認 V1-G7 發布驗收通過（#1 [6579982038](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6579982038)，證據彙整在 [#260](https://github.com/YiCheng0608/stock-lab/issues/260)）；[V1 milestone](https://github.com/YiCheng0608/stock-lab/milestone/1) 於 2026-11-03 關閉。G7 的驗收要點見[附錄](#附錄v1-g7-發布驗收已通過)。
- **版本**：`v1.0` tag 打在發佈 branch `release/v1` 的最後一個 commit（`16a93ba`）。之後的發佈不再開 `release/*` 雙 PR，改由 master 上的 annotated tag 與 `tools/ops/deploy.sh` 部署（使用者 2026-10-28 決定，[RELEASE](RELEASE.md#流程)）；排程在 Docker 切換（#342）後由 scheduler 容器執行。
- **之後**：V1 之後的任務在 [V1.1 體驗與策略](https://github.com/YiCheng0608/stock-lab/milestone/2) 等 milestone；下面的 V1 範圍基線與 gate 是已交付的範圍，新增範圍照[「後版保留」一段](#v1-範圍基線2026-10-17-核定)：由統籌先做，策略進產品與下架由使用者決定。

## V1 範圍基線（2026-10-17 核定）

使用者於 2026-10-17 核定。V1 定位為 **研究輔助 app**：像一般股票 app 可查個股資訊，並以國內外新聞與技術指標給出建議進出點，每日排程更新熱門族群、候選股票與進出點。

- **範圍**：台灣上市（TWSE）與上櫃（TPEx）全部普通股；ETF 收集並分類，但不進候選清單。
- **使用者需求對應**：N1 個股資訊（K 線、成交量、均線、MACD、RSI、KD、布林、籌碼、新聞）；N2 依新聞與技術指標分析建議進出點；N3 每日排程更新國內外新聞、熱門族群與熱門股候選，並據此更新進出點。
- **顯示原則**：有資料就顯示並標來源與資料日期；缺資料留空並標「無資料」，不補零、不混來源、不以較早或未來日替代；LLM 推論與來源事實分欄並標「推論」。
- **資料與保存**：官方 TWSE／TPEx 整批下載為每日主來源（行情、法人、融資、官方事件），FinMind 補歷史與缺口；先回補 2～3 年日線；指標每日批次計算標量，不預存陣列；raw 回應保留 30～90 天；單一 SQLite 檔（全市場 10 年行情＋籌碼＋索引約 2.5 GB）。
- **新聞**：每日排程抓國內與國際免費公開來源進 DB；保存來源、時間、標題、摘要、關聯個股／族群、方向判讀、原文連結，正文可選；去重與時間規則依[新聞規格](NEWS_SPEC.md)。
- **熱門族群**：官方產業分類＋人工維護題材表（版本化、含生效／失效日）為底（新聞聚合的題材建議已於 #629 移除，題材表只由人工維護）；`hot_group_v1` 五分項沿用，產業與題材各算一榜並可切換。
- **進出點**：規則式為主，保留 `breakout_v1`／`pullback_v1` 原公式與版本，新增指標條件以升版方式加入；技術＋籌碼＋新聞情緒評分只用於排序；LLM 只寫說明文字；進場區／停損／目標／RR 由策略與 ATR 推算。
- **指標**：MA5／10／20／60／120、MACD(12,26,9)、RSI(6,12)、KD(9,3,3)、布林(20,2)、成交量與量均；參數變更以版本記錄。

使用者層級決策記在[治理 Issue #1](https://github.com/YiCheng0608/stock-lab/issues/1)，必要任務納入 [V1 milestone](https://github.com/YiCheng0608/stock-lab/milestone/1)，整體發布由 V1-G7 與 milestone 承接（已完成，見 [V1 已完成](#v1-已完成)）。任務與 gate 的對應見[工作手冊](WORKFLOW.md#版本範圍與完成判定)。

| 能力 gate | V1 必要邊界與驗收要點 |
| --- | --- |
| V1-G1 全市場每日資料與排程 | 每日排程以官方整批來源更新全部上市／上櫃普通股的日行情、三大法人、融資與官方事件並寫入 DB；失敗可重跑且冪等；回補至少 2 年日線；每筆保留來源、資料日期與擷取時間；缺日與來源失敗分開記錄，不補零。 |
| V1-G2 個股頁圖表與指標 | 任一普通股可看日／週 K 線、成交量、MA5／10／20／60／120 與可切換的 MACD／RSI／KD／布林面板；指標由保存的日線每日批次計算，公式與參數版本化；資料不足的指標留空並說明根數不足；頁面顯示資料日期與來源。 |
| V1-G3 新聞管線 | 每日排程抓國內與國際新聞進 DB，去重、保留來源與時間；LLM 產出摘要、關聯個股／族群、正負向判讀並分欄保存、標推論與模型／提示版本；新聞頁可分國內／國際瀏覽、看關聯與原文連結；個股頁顯示該股新聞時間線。 |
| V1-G4 族群定義與熱門族群榜 | 官方產業分類每日更新；題材表版本化、含生效／失效日與來源證據；新聞聚合的新題材建議曾標推論、不自動進榜，已於 #629 移除；`hot_group_v1` 對產業與題材各算一榜，族群頁可看成員、熱度走勢與相關新聞；今日頁顯示熱門族群 Top 10。 |
| V1-G5 進出點與每日候選清單 | 規則式策略每日對全市場評估，給出成立／未成立／資料不足與進場區、停損、目標、RR；評分排序含技術、籌碼、新聞情緒且各分項可見；今日頁產出明日候選 10～20 檔並附理由與所屬族群；LLM 說明文字標推論；零候選是合法結果，不湊名單。 |
| V1-G6 計畫與追蹤回看 | 使用者可把候選或個股加入追蹤並保存計畫（策略、價位、建立日、版本）；排程每日更新待觸發／已觸發／到期／失效狀態與結果；行動頁可回看歷史結果；計畫、模擬結果與實際持倉分開，不宣稱真實成交或勝率。 |
| V1-G7 發布驗收 | 已通過（2026-11-02）；驗收要點見[附錄](#附錄v1-g7-發布驗收已通過)。 |

完整公式以[canonical 規格](spec/README.md)為準，新增指標條件以升版加入，不改寫既有版本結果；分類與有效期間依[分類契約](INDUSTRY_CLASSIFICATION.md)。

後版保留：主力／券商分點、九類法人方向、AI 預測與校準勝率、做空、擴市場。要不要加新能力等範圍取捨照 [AGENTS「角色」](../AGENTS.md#角色)，由統籌先做、在 #1 留 `決定：`；策略進產品與下架仍由使用者決定（[#1 7200479974](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7200479974)）；AC 不自行降低（[AGENTS「工程原則」](../AGENTS.md#工程原則)）。

## 保留的產品取捨

- 盤後 long、最早 T+1、數天至數週；精確期間與做空待決，T+5／T+20 是追蹤窗口，不當退出日。
- 只用免費公開來源，選用與限制見[資料來源](DATA_SOURCES.md)。
- 保留研究、模擬追蹤、持倉風險與來源追溯。
- LLM 做什麼、不做什麼照 [AGENTS「工程原則」](../AGENTS.md#工程原則)的 LLM 一點（新聞判讀、早盤判讀、今日名單），結果標推論；經本機 Codex 或 Claude Code 無介面模式用使用者訂閱帳號呼叫，不用 API 計費。勝率顯示條件見[產品規格 §8](PRODUCT_SPEC.md#8-ai-的角色與完成條件)。
- 第一版不含自動下單、盤中即時交易、無來源 AI 報價與未驗證勝率。盤中即時**通知**不在此限：今日名單的股票觸及頁面上的 AI 進場、停損或目標價，或我的追蹤的股票觸及計畫保存的價位時傳 Telegram，只陳述價位、不寫成下單指示（[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)），來源為富果行情 API（[#756](https://github.com/YiCheng0608/stock-lab/issues/756)），做法依該單的決定（使用者 2026-11-15 提出，[#1 6888509471](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6888509471)）。本機排程屬 V1 範圍；刪正式 DB 的資料、採購、帳戶仍須個別授權；部署見 [AGENTS「角色」](../AGENTS.md#角色)。

## 附錄：V1-G7 發布驗收（已通過）

V1 範圍基線的最後一個 gate，2026-11-02 通過（[V1 已完成](#v1-已完成)）。原驗收要點：發佈 branch `release/v1` 的排程連續跑過至少 5 個交易日並產出候選與新聞判讀；同一份程式在正式 DB 副本上重播最近 5 個交易日，計算結果正確；verify 的五個頁面組（今日可買（含大盤）、觀察中、族群、個股、新聞）以真實 DB 資料完成「今日→族群→個股→追蹤」端到端操作並經獨立 review；required CI、文件與版本證據齊全；阻擋缺陷為 0；統籌確認後才關 milestone。部署另需授權。窗口期間的發佈隔離見 [RELEASE 的 V1 發佈隔離（歷史）](RELEASE.md#v1-發佈隔離歷史)。
