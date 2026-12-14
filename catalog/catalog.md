# #1580 異象清單對照 A（價格、交易、選擇權、事件、其他）

- 來源：OpenSourceAP/CrossSection `SignalDoc.csv`，commit `9f053398c4995651d822e90d81526d0644c6f3e5`（2026-10-27），sha256 `0ceb11020c2138c2477b732948beaac2e67ccaad8428753e3a79af2bb5ea0178`，GPL-2.0。
- 範圍：`Cat.Signal`＝`Predictor`，`Cat.Data` 是 Price 45、Trading 13、Options 9、Event 8、Other 12，合計 87。
- 只計數：Drop 5、Placebo 114（Drop/Accounting 1、Drop/Other 1、Drop/Price 3、Placebo/Accounting 96、Placebo/Analyst 3、Placebo/Price 8、Placebo/Trading 7）。
- 對照的版本：`docs/spec/evidence.md` 在 master `e6bdd344`（到第五十五輪 BU1）。
- 狀態依下列順序取第一個符合的；同時符合後面的（例如同機制又缺資料），寫在理由欄。「同機制」只依定義判斷，沒有看任何一輪報告的數字。

## 各狀態計數

| 狀態 | 個數 |
| --- | ---: |
| 已登記 | 13 |
| 已評估不登記 | 22 |
| 同機制 | 37 |
| 缺資料 | 13 |
| 資料晚於 2017 年底 | 0 |
| 不適用 | 1 |
| 候選 | 1 |
| 合計 | 87 |

## 對照表

| Acronym | Cat.Data | Cat.Economic | Authors | Year | Journal | 狀態 | 對應的代號或理由 | 依據的 evidence.md 段落 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AnnouncementReturn | Price | earnings event | Chan, Jegadeesh and Lakonishok | 1996 | JF | 已登記 | AE1：公告前後 a−1～a+1 的超額報酬（EAR），CZ 是連續排序、AE1 是 EAR>0 的事件 | 第二十二輪：AE1 |
| Beta | Price | risk | Fama and MacBeth | 1973 | JPE | 同機制 | Z3（beta_240）同一個量；CZ 方向是大者先，Z3 是小者先 | 第八輪：Z1～Z4 |
| BetaFP | Price | other | Frazzini and Pedersen | 2014 | JFE | 同機制 | Z3（Frazzini & Pedersen 2014，Dimson beta） | 第八輪：Z1～Z4 |
| BetaLiquidityPS | Price | liquidity | Pastor and Stambaugh | 2003 | JPE | 已評估不登記 | 第十九輪：流動性 beta，流動性類已有 W1、J4，又是 beta 類 | 第十九輪：D1、D2（提問時另外考慮過） |
| BetaTailRisk | Price | risk | Kelly and Jiang | 2014 | RFS | 已評估不登記 | 第十九輪：尾部風險 beta，和 G2、Z3 同一類 | 第十九輪：D1、D2（提問時另外考慮過） |
| betaVIX | Price | volatility | Ang et al. | 2006 | JF | 缺資料 | 期交所 VIX 歷史只留近 3 個月，沒有免費來源（DATA_SOURCES #1315）；研究 DB 沒有自算的 VIX | — |
| CoskewACX | Price | risk | Ang, Chen and Xing | 2006 | RFS | 同機制 | G2（coskew_240，日報酬共偏態小者先），只差窗口 | 第十八輪：G1、G2 |
| Coskewness | Price | risk | Harvey and Siddique | 2000 | JF | 已登記 | G2（coskew_240，Harvey & Siddique 2000） | 第十八輪：G1、G2 |
| FirmAgeMom | Price | momentum | Zhang | 2006 | JF | 同機制 | X1（動能類）加年輕公司條件；第十一輪 L5：不從 F2 的結果挑動能類的變形 | 第十一輪：L1～L4 |
| High52 | Price | momentum | George and Hwang | 2004 | JF | 已登記 | X2（high_gap_240，George & Hwang 2004） | 第一輪：X1～X8 |
| IdioVol3F | Price | volatility | Ang et al. | 2006 | JF | 已評估不登記 | 第十六輪 N4（低特質波動）；第八輪也列過 | 第十六輪：N1～N3 |
| IdioVolAHT | Price | volatility | Ali, Hwang, and Trombley | 2003 | JFE | 同機制 | N4／V1（波動小者先），只換量法與窗口 | 第十六輪：N1～N3 |
| IndMom | Price | momentum | Grinblatt and Moskowitz | 1999 | JF | 已評估不登記 | 第十三、十四輪：產業動能，動能類、M1 已是族群報酬；第三十六輪：和 C1 同一機制 | 第十三輪：U1～U3（提問時另外考慮過） |
| IndRetBig | Price | lead lag | Hou | 2007 | RFS | 已登記 | L4（同產業龍頭帶跟隨者，Hou 2007） | 第十一輪：L1～L4 |
| IntMom | Price | momentum | Novy-Marx | 2012 | JFE | 同機制 | X1（動能類），窗口 t−12～t−6；第十一輪 L5 的理由 | 第十一輪：L1～L4 |
| LRreversal | Price | long term reversal | De Bondt and Thaler | 1985 | JF | 已登記 | W2（reversal_720_240＝第 13～36 個月報酬小者先） | 第六輪：W1～W4 |
| MaxRet | Price | volatility | Bali, Cakici, and Whitelaw | 2011 | JFE | 已評估不登記 | 第十二輪：MAX 效應，和 Z2 同一類的彩券偏好 | 第十二輪：J1～J4（提問時另外考慮過） |
| Mom12m | Price | momentum | Jegadeesh and Titman | 1993 | JF | 同機制 | X1（動能類）；第十一輪 L5：再提 12-1 動能分不出是不是看結果挑的 | 第十一輪：L1～L4 |
| Mom12mOffSeason | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | X1（動能類，扣掉同月份） | 第十一輪：L1～L4 |
| Mom6m | Price | momentum | Jegadeesh and Titman | 1993 | JF | 同機制 | X1（momentum_120），只差跳過最近一個月 | 第一輪：X1～X8 |
| Mom6mJunk | Price | momentum | Avramov et al | 2007 | JF | 缺資料 | 信用評等的歷史沒有免費來源（DATA_SOURCES #1450） | — |
| MomOffSeason | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W2（長期反轉），只差扣掉同月份與窗口 | 第六輪：W1～W4 |
| MomOffSeason06YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W2，窗口 6～10 年 | 第六輪：W1～W4 |
| MomOffSeason11YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W2，窗口 11～15 年 | 第六輪：W1～W4 |
| MomOffSeason16YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W2，窗口 16～20 年；另外資料要 20 年，上市最早 2024 年 | 第六輪：W1～W4 |
| MomRev | Price | momentum | Chan and Ko | 2006 | JOIM | 同機制 | X1 與 W2 的合成（已知量的合成，AB3 的前例） | 第二十輪：AB1、AB2 |
| MomSeason | Price | other | Heston and Sadka | 2008 | JFE | 已登記 | W4（season_5y，Heston & Sadka 2008），年數 1～5 對 2～5 | 第六輪：W1～W4 |
| MomSeason06YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W4，窗口 6～10 年 | 第六輪：W1～W4 |
| MomSeason11YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W4，窗口 11～15 年；另外資料要 15 年，上市最早 2019 年 | 第六輪：W1～W4 |
| MomSeason16YrPlus | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W4，窗口 16～20 年；另外資料要 20 年 | 第六輪：W1～W4 |
| MomSeasonShort | Price | other | Heston and Sadka | 2008 | JFE | 同機制 | W4，只用去年同月 | 第六輪：W1～W4 |
| MomVol | Price | momentum | Lee and Swaminathan | 2000 | JF | 同機制 | X1（動能類）加高週轉條件 | 第十一輪：L1～L4 |
| MRreversal | Price | long term reversal | De Bondt and Thaler | 1985 | JF | 同機制 | W2，窗口 13～18 個月 | 第六輪：W1～W4 |
| Price | Price | other | Blume and Husic | 1973 | JF | 同機制 | L3（price_raw）同一個量、方向相反；L3 事先定為買高價、不比較另一邊 | 第十一輪：L1～L4 |
| PriceDelayRsq | Price | lead lag | Hou and Moskowitz | 2005 | RFS | 已登記 | Y3（delay_52w，Hou & Moskowitz 的 D1） | 第七輪：Y1～Y4 |
| PriceDelaySlope | Price | lead lag | Hou and Moskowitz | 2005 | RFS | 同機制 | Y3，同一個迴歸換統計量 | 第七輪：Y1～Y4 |
| PriceDelayTstat | Price | lead lag | Hou and Moskowitz | 2005 | RFS | 同機制 | Y3，同一個迴歸換統計量 | 第七輪：Y1～Y4 |
| RealizedVol | Price | volatility | Ang et al. | 2006 | JF | 同機制 | V1（vol_60 小者先），只差窗口 | 第五輪：V1～V3 |
| ResidualMomentum | Price | momentum | Blitz, Huij and Martens | 2011 | JEmpFin | 已評估不登記 | 第十一輪 L5（剩餘動能，Blitz, Huij & Martens 2011） | 第十一輪：L1～L4 |
| retConglomerate | Price | lead lag | Cohen and Lou | 2012 | JFE | 缺資料 | 研究 DB 沒有事業部門資料；部門與地區別沒有免費來源（DATA_SOURCES #1458） | — |
| ReturnSkew | Price | risk | Bali, Engle and Murray | 2015 | Book | 同機制 | Z2（skew_240 小者先），只差窗口 | 第八輪：Z1～Z4 |
| ReturnSkew3F | Price | risk | Bali, Engle and Murray | 2015 | Book | 同機制 | Z2，殘差偏態 | 第八輪：Z1～Z4 |
| Size | Price | size | Banz | 1981 | JFE | 已評估不登記 | 第十七、十八、二十四輪：規模是 X5 的反面 | 第十七輪：A1～A3（提問時另外考慮過） |
| STreversal | Price | short-term reversal | Jegadeesh | 1990 | JF | 已登記 | V2（momentum_20 小者先，Jegadeesh 1990），V2 限成交金額前 150 名 | 第五輪：V1～V3 |
| TrendFactor | Price | momentum | Han, Zhou, Zhu | 2016 | JFE | 同機制 | 第十四輪移動平均距離（和 X2 同類）、第十九輪區間突破（趨勢類）；用資料估權重的合成（AB3） | 第十四輪：K1～K3（提問時另外考慮過） |
| BidAskSpread | Trading | liquidity | Amihud and Mendelson | 1986 | JFE | 已評估不登記 | 第十三輪：高低價估的價差（Corwin & Schultz 2012），流動性類 | 第十三輪：U1～U3（提問時另外考慮過） |
| DolVol | Trading | volume | Brennan, Chordia, Subra | 1998 | JFE | 同機制 | X5 的排序量（60 日平均成交金額）反過來；第十七、十八輪：規模是 X5 的反面 | 第十七輪：A1～A3（提問時另外考慮過） |
| Illiquidity | Trading | liquidity | Amihud | 2002 | JFM | 已登記 | W1（amihud_60，Amihud 2002），窗口 60 日對 12 個月 | 第六輪：W1～W4 |
| ProbInformedTrading | Trading | liquidity | Easley, Hvidkjaer and O'Hara | 2002 | JF | 缺資料 | 要逐筆、帶買賣方向的成交；個股逐筆沒有免費來源（DATA_SOURCES #1315） | — |
| ShareVol | Trading | volume | Datar, Naik and Radcliffe | 1998 | JFM | 已評估不登記 | 第十七、十八輪：週轉率（Datar, Naik & Radcliffe 1998），流動性類已有 W1、J4 | 第十七輪：A1～A3（提問時另外考慮過） |
| ShortInterest | Trading | short sale constraints | Dechow et al. | 2001 | JFE | 已評估不登記 | 第二十三輪 AF4（低空單比率），和 B1 同一族；第三十六輪 short_int | 第二十三輪：AF1、AF2 |
| std_turn | Trading | liquidity | Chordia, Subra, Anshuman | 2001 | JFE | 同機制 | Y2（turnover_cv_240，Chordia, Subrahmanyam & Anshuman 2001） | 第七輪：Y1～Y4 |
| VolMkt | Trading | volume | Haugen and Baker | 1996 | JFE | 已評估不登記 | 第十七、十八輪：週轉率（成交金額 ÷ 市值），流動性類 | 第十七輪：A1～A3（提問時另外考慮過） |
| VolSD | Trading | liquidity | Chordia, Subra, Anshuman | 2001 | JFE | 同機制 | Y2（同一篇 Chordia, Subrahmanyam & Anshuman 2001） | 第七輪：Y1～Y4 |
| VolumeTrend | Trading | volume | Haugen and Baker | 1996 | JFE | 候選 | 前五十五輪沒有用過成交量的長期趨勢；最近的是 Z1（5 日 ÷ 60 日異常量，大者先）。#1314 第 86 項（#1580 決定 7683643934） | — |
| zerotrade12M | Trading | liquidity | Liu | 2006 | JFE | 同機制 | 同 zerotrade6M | 第十三輪：U1～U3（提問時另外考慮過） |
| zerotrade1M | Trading | liquidity | Liu | 2006 | JFE | 同機制 | 同 zerotrade6M | 第十三輪：U1～U3（提問時另外考慮過） |
| zerotrade6M | Trading | liquidity | Liu | 2006 | JFE | 同機制 | 第十三輪零報酬日（流動性類）；母體 20 日均量 ≥ 1,000 張時，量退化成週轉率（第十七輪週轉率） | 第十三輪：U1～U3（提問時另外考慮過） |
| CPVolSpread | Options | optionrisk | Bali and Hovakimian | 2009 | MS | 已評估不登記 | 第四十一輪：個股選擇權隱含波動差（Cremers & Weinbaum），約 40 檔、只存摘要、沒有逐履約價 | 第四十一輪：BB1（提問時另外考慮過） |
| dCPVolSpread | Options | informed trading | An, Ang, Bali, Cakici | 2014 | JF | 同機制 | CPVolSpread 的變化（第四十一輪不列的隱含波動差） | 第四十一輪：BB1（提問時另外考慮過） |
| dVolCall | Options | informed trading | An, Ang, Bali, Cakici | 2014 | JF | 缺資料 | 研究 DB 沒有個股選擇權的隱含波動（option_daily_summary 只有量與未沖銷） | 第四十一輪：BB1 |
| dVolPut | Options | informed trading | An, Ang, Bali, Cakici | 2014 | JF | 缺資料 | 同 dVolCall | 第四十一輪：BB1 |
| OptionVolume1 | Options | volume | Johnson and So | 2012 | JFE | 已評估不登記 | 第四十八輪 BJ2（權證成交占比，Johnson & So 2012）；第四十一輪 BB4 | 第四十八輪：BJ1 |
| OptionVolume2 | Options | volume | Johnson and So | 2012 | JFE | 同機制 | OptionVolume1 對自己 6 個月平均（BJ2、BB4） | 第四十八輪：BJ1 |
| RIVolSpread | Options | optionrisk | Bali and Hovakimian | 2009 | MS | 缺資料 | 研究 DB 沒有個股選擇權的隱含波動 | 第四十一輪：BB1 |
| skew1 | Options | optionrisk | Xing, Zhang and Zhao | 2010 | JFQA | 缺資料 | 研究 DB 沒有個股選擇權逐履約價的隱含波動 | 第四十一輪：BB1 |
| SmileSlope | Options | optionrisk | Yan | 2011 | JFE | 同機制 | CPVolSpread（第四十一輪不列的隱含波動差） | 第四十一輪：BB1（提問時另外考慮過） |
| AgeIPO | Event | other | Ritter | 1991 | JF | 缺資料 | 研究 DB 沒有公司設立年 | — |
| DivInit | Event | payout indicator | Michaely, Thaler and Womack | 1995 | JF | 已登記 | K1（div_initiation，Michaely, Thaler & Womack 1995） | 第十四輪：K1～K3 |
| DivOmit | Event | payout indicator | Michaely, Thaler and Womack | 1995 | JF | 已評估不登記 | 第三十三輪：決議不分派（停發）之後，要放空，引擎只做多 | 第三十三輪：AR2（提問時另外考慮過） |
| DivSeason | Event | payout indicator | Hartzmark and Salomon | 2013 | JFE | 已登記 | W3（expected_ex_28，Hartzmark & Solomon 2013） | 第六輪：W1～W4 |
| ExchSwitch | Event | other | Dharan and Ikenberry | 1995 | JF | 已評估不登記 | 第十二輪：轉板上市（Dharan & Ikenberry 1995）是負漂移，引擎只做多 | 第十二輪：J1～J4（提問時另外考慮過） |
| IndIPO | Event | external financing | Ritter | 1991 | JF | 已評估不登記 | 第十四輪：上市年數（Ritter 1991），新上市之後跑輸，要放空 | 第十四輪：K1～K3（提問時另外考慮過） |
| RDIPO | Event | R&D | Gou, Lev and Shi | 2006 | JBFA | 不適用 | 只有空方（IPO 且沒有研發之後跑輸） | — |
| Spinoff | Event | other | Cusatis, Miles and Woolridge | 1993 | JFE | 缺資料 | 研究 DB 沒有分割（spin-off）新設公司的事件表 | — |
| CitationsRD | Other | profitability alt | Hirschleifer, Hsu and Li | 2013 | JFE | 缺資料 | 專利公報沒有被引次數（第五十五輪：被引版 IE 不用） | 第五十五輪：BU1 |
| CustomerMomentum | Other | lead lag | Cohen and Frazzini | 2008 | JF | 已評估不登記 | 第四十九輪 CS1：公司層級客戶供應商沒有免費來源 | 第四十九輪：BL1（提問時另外考慮過） |
| FirmAge | Other | info proxy | Barry and Brown | 1984 | JFE | 已評估不登記 | 第十四輪：上市年數，新上市跑輸要放空、轉板標的第一根不是上市日 | 第十四輪：K1～K3（提問時另外考慮過） |
| Governance | Other | other | Gompers, Ishii and Metrick | 2003 | QJE | 同機制 | BH2（治理評鑑前 20%，GIM 的做多那一邊）；台股沒有 G-index | 第四十七輪：BH2 |
| Herf | Other | other | Hou and Robinson | 2006 | JF | 已評估不登記 | 第十六輪：產業集中度（Hou & Robinson 2006），資料理由（營收下市股缺口、官方產業粗） | 第十六輪：N1～N3（提問時另外考慮過） |
| HerfAsset | Other | other | Hou and Robinson | 2006 | JF | 已評估不登記 | 同 Herf（同一篇）；分母換總資產。理由 1、2 已由 quarterly_statements 解決；理由 3 仍在（#1580 決定 7683643934） | 第十六輪：N1～N3（提問時另外考慮過） |
| HerfBE | Other | other | Hou and Robinson | 2006 | JF | 已評估不登記 | 同 Herf（同一篇）；分母換權益。理由 1、2 已由 quarterly_statements 解決；理由 3 仍在（#1580 決定 7683643934） | 第十六輪：N1～N3（提問時另外考慮過） |
| hire | Other | investment alt | Bazdresch, Belo and Lin | 2014 | JPE | 缺資料 | 員工人數的長歷史沒有免費來源（DATA_SOURCES #1430） | — |
| iomom_cust | Other | lead lag | Menzly and Ozbas | 2010 | JF | 已登記 | BL1（客戶產業報酬領先，Menzly & Ozbas 2010） | 第四十九輪：BL1 |
| iomom_supp | Other | lead lag | Menzly and Ozbas | 2010 | JF | 已評估不登記 | 第四十九輪 B：上游的方向不定、同一張表 | 第四十九輪：BL1 |
| PatentsRD | Other | profitability alt | Hirschleifer, Hsu and Li | 2013 | JFE | 已登記 | BU1（IE＝發明專利 ÷ 研發，Hirshleifer, Hsu & Li 2013） | 第五十五輪：BU1 |
| sinAlgo | Other | other | Hong and Kacperczyk | 2009 | JFE | 缺資料 | 要事業部門與細產業；研究 DB 沒有，細產業沒有免費來源（DATA_SOURCES #1319） | — |
