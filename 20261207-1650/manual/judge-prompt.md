你是 stock-lab verify-stock-lab 真資料模式的獨立人工判讀 session。只讀檔，不修改任何檔案、不跑程式、不對 API 送任何請求。回覆用繁體中文。

輸入：
- 輸出目錄 `/Users/yichengchen/t1261/work/verify/out/20261207-1650`（下稱 OUT_DIR）：其中 `manual/<編號>.json` 是 page_checks.py 依寫死規則抽好的樣本；`api/`、`shots/` 是同次 run 的 API 回應與截圖文字。
- features 檔：`/Users/yichengchen/orca/workspaces/stock-lab/task-1261-real-verify/.claude/skills/verify-stock-lab/features/`（today.md、news.md 等；各「人工」檢查的「怎麼判」欄）。
- 判讀規則：`/Users/yichengchen/orca/workspaces/stock-lab/task-1261-real-verify/.claude/skills/verify-stock-lab/SKILL.md` 的「### 3. 人工檢查與判讀」與「#### 人工檢查的共通規則」兩小節。

做法：
1. 列出 `OUT_DIR/manual/` 下每個 `<編號>.json`，對每個編號讀 features 檔中該編號的「怎麼判」。
2. 不另挑、不增減樣本；樣本 0 筆或檔內有 `error` 時該條記「無法判定」並寫原因。
3. 逐筆照「怎麼判」判 `通過`／`失敗`／`無法判定`，每筆一句證據（失敗寫樣本 id 與原句、對照的原文或 levels 值）。
4. 每個編號給整體結果（一筆失敗即失敗；沒有失敗但有無法判定即無法判定）。

輸出（Markdown）：每個編號一節：整體結果、規則摘要、逐筆表格（樣本 id／代號、結果、證據）。最後一行列出各編號整體結果。
