# #1941 搜尋紀錄的說明

2026-12-27，照決定 8119248834。逐筆在 `records.csv`，沒有篩的連結在 `not_screened.csv`。

## 停在哪裡

送了 2 條檢索式，篩 11 篇，沒有一篇通過初篩，所以停。沒有細讀，沒有候選，也沒有算機率。

| 分類 | #1 | #2 | 合計 |
| --- | ---: | ---: | ---: |
| 做過或對照過 | 2 | 0 | 2 |
| 做過的機制，只換成在放量大漲的股票裡 | 1 | 0 | 1 |
| 不是選股規則 | 1 | 2 | 3 |
| 讀不到，沒辦法判斷 | 2 | 3 | 5 |
| 合計 | 6 | 5 | 11 |

讀不到的 5 篇用掉篩選額度，但不能說「不合格」。

## 沒有送的檢索式

3. `China Korea Japan stocks large price jumps high turnover which continue which reverse cross-section`
4. `return continuation versus reversal after large price increases conditional on volume news and investor type`
5. `stock price jump drift informed trading versus attention-driven buying short horizon winners`
6. `high volume breakout stocks continuation versus failure predictors weekly returns long-only transaction costs`

## 查重

- Wong (1997)：樣本是單日大漲的股票，期間是 5～20 日，這兩項符合初篩；不收是因為機制就是動能。`topic-wong.json` 的 `check` 是 exit 1，輸出在 `check-wong.txt`。
- 謝俊魁 (2009)：`topic-hsieh.json` 的 `check` 是 exit 1，輸出在 `check-hsieh.txt`。題目檔的作者寫英文 Hsieh，因為 `check` 的 `literature` 欄只讀英文。

## 怎麼讀的

網頁由 WebFetch 抓。三份 PDF 抓下來後，在本機用 macOS 內建的 PDFKit 抽前幾頁文字。標題與作者沒看到的寫「沒讀到」，沒有從搜尋結果的轉述去猜是哪一篇。
