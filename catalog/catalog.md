# 異象清單對照 B（#1581）

來源：Chen & Zimmermann `OpenSourceAP/CrossSection` 的 `SignalDoc.csv`，commit `9f053398c499`（2026-10-27），GPL-2.0。範圍：`Cat.Signal` 是 `Predictor`、`Cat.Data` 是 `Accounting`、`Analyst`、`13F`，共 125 個。對照的是 `docs/spec/evidence.md`（master `e6bdd344`）。只依定義判斷，沒有用任何一輪報告或狀態紀錄的數字；只寫清單、代號與計數，不寫個股。

## 各狀態的計數

| 狀態 | Accounting | Analyst | 13F | 合計 |
| --- | --- | --- | --- | --- |
| 已登記 | 5 | 0 | 0 | 5 |
| 已評估不登記 | 30 | 0 | 1 | 31 |
| 同機制 | 54 | 0 | 0 | 54 |
| 缺資料 | 8 | 18 | 3 | 29 |
| 資料晚於 2017 年底 | 1 | 0 | 0 | 1 |
| 不適用 | 0 | 0 | 4 | 4 |
| 候選 | 1 | 0 | 0 | 1 |
| 合計 | 99 | 18 | 8 | 125 |

## 對照表

| Acronym | Cat.Data | Cat.Economic | Authors | Year | Journal | 狀態 | 對應的代號或理由 | 依據的 evidence.md 段落 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BM | Accounting | valuation | Stattman | 1980 | Other | 已登記 | AF1（股價淨值比小者先＝B/M 大者先；季頻、用官方 pb） | 第二十三輪：AF1、AF2 |
| BookLeverage | Accounting | leverage | Fama and French | 1992 | JF | 已登記 | AH1（負債總額 ÷ 總資產小者先） | 第二十五輪：AH1 |
| Cash | Accounting | asset composition | Palazzo | 2012 | JFE | 已登記 | AG2（現金 ÷ 總資產大者先，Palazzo 2012） | 第二十四輪：AG2 |
| ChTax | Accounting | other | Thomas and Zhang | 2011 | JAR | 已登記 | N2（所得稅費用的季節差，Thomas & Zhang 2011；分母是營收，不是資產） | 第十六輪：N1～N3 |
| ShareIss1Y | Accounting | external financing | Pontiff and Woodgate | 2008 | JF | 已登記 | A1（淨增發：股數一年的對數變化，扣掉配股；Pontiff & Woodgate 2008） | 第十七輪：A1～A3 |
| DelBreadth | 13F | ownership | Chen, Hong and Stein | 2002 | JFE | 已評估不登記 | BA2（持有基金數增加：用 `fund_holdings` 代替 13F）；AJ2、AP4（外資持股一年增加） | 第四十輪：BA1；第二十六輪：AJ1；第三十一輪：沒有登記 |
| Accruals | Accounting | accruals | Sloan | 1996 | AR | 已評估不登記 | BE1（資產負債表法的應計，Sloan 1996 原式）；現金流量表版已登記為 AF2 | 第四十四輪：沒有登記；第二十三輪：AF1、AF2 |
| AdExp | Accounting | R&D | Chan, Lakonishok and Sougiannis | 2001 | JF | 已評估不登記 | 廣告支出：研究 DB 沒有廣告費（XBRL 只有少數公司標記） | 第三十二輪：AQ2（另外考慮過） |
| AssetGrowth | Accounting | investment | Cooper, Gulen and Schill | 2008 | JF | 已評估不登記 | AF3（低資產成長，Cooper, Gulen & Schill 2008） | 第二十三輪：AF1、AF2 |
| CBOperProf | Accounting | profitability | Ball et al. | 2016 | JFE | 已評估不登記 | AH2（現金基礎營業獲利能力，Ball 等 2016） | 第二十五輪：AH1 |
| CF | Accounting | valuation | Lakonishok, Shleifer, Vishny | 1994 | JF | 已評估不登記 | AG4（高現金流量收益率，Lakonishok, Shleifer & Vishny 1994） | 第二十四輪：AG2 |
| ChInv | Accounting | investment alt | Thomas and Zhang | 2002 | RAS | 已評估不登記 | AG1、BE3（存貨變動，Thomas & Zhang 2002） | 第二十四輪：AG2；第四十四輪：沒有登記 |
| CompEquIss | Accounting | external financing | Daniel and Titman | 2006 | JF | 已評估不登記 | D4（綜合發行，Daniel & Titman 2006） | 第十九輪：D1、D2 |
| ConvDebt | Accounting | external financing | Valta | 2016 | JFQA | 已評估不登記 | 應付公司債：發行可轉債後較差的文獻要放空，欄位也不分可轉債 | 第三十輪：AN1（另外考慮過） |
| EarningsSurprise | Accounting | earnings growth | Foster, Olsen and Shevlin | 1984 | AR | 已評估不登記 | SUE（Foster, Olsen & Shevlin 1984）：和 X4 的 `eps_growth_yield` 同一件事 | 第十四輪：K1～K3（另外考慮過） |
| EntMult | Accounting | valuation | Loughran and Wellman | 2011 | JFQA | 已評估不登記 | AN2（企業價值倍數收益率），第三十二輪 AQ5 重提仍不登記 | 第三十輪：AN1；第三十二輪：AQ2 |
| EP | Accounting | valuation | Basu | 1977 | JF | 已評估不登記 | 本益比：X4 的變形 | 第二十四輪：AG2（另外考慮過） |
| GP | Accounting | profitability | Novy-Marx | 2013 | JFE | 已評估不登記 | AD4（毛利獲利能力，Novy-Marx 2013） | 第二十一輪：AD1 |
| GrSaleToGrOverhead | Accounting | sales growth | Abarbanell and Bushee | 1998 | AR | 已評估不登記 | A4、G4（營業費用與營收的成長差 `sga_gap`） | 第十七輪：A1～A3；第十八輪：G1、G2 |
| Investment | Accounting | investment | Titman, Wei and Xie | 2004 | JFQA | 已評估不登記 | AG3（低異常資本支出，Titman, Wei & Xie 2004） | 第二十四輪：AG2 |
| NetDebtFinance | Accounting | external financing | Bradshaw, Richardson, Sloan | 2006 | JAE | 已評估不登記 | AN3（有息負債淨增加，Bradshaw, Richardson & Sloan 2006） | 第三十輪：AN1 |
| NetDebtPrice | Accounting | leverage | Penman, Richardson and Tuna | 2007 | JAR | 已評估不登記 | AV 的 `debt_price`（有息負債對市值）：價值族 | 第三十六輪：沒有登記 |
| NetPayoutYield | Accounting | valuation | Boudoukh et al. | 2007 | JF | 已評估不登記 | 淨發放殖利率（Boudoukh 等 2007）：V3 與 A1 的合成 | 第十八輪：G1、G2（另外考慮過） |
| NOA | Accounting | asset composition | Hirshleifer et al. | 2004 | JAE | 已評估不登記 | AM3（低淨營運資產，Hirshleifer 等 2004） | 第二十九輪：AM1 |
| OperProfRD | Accounting | profitability | Ball et al. | 2016 | JFE | 已評估不登記 | 加回研發的營業利益率：AB1 的變形 | 第三十二輪：AQ2（另外考慮過） |
| OPLeverage | Accounting | other | Novy-Marx | 2011 | ROF | 已評估不登記 | AN4（營運槓桿，Novy-Marx 2011） | 第三十輪：AN1 |
| OrgCap | Accounting | R&D | Eisfeldt and Papanikolaou | 2013 | JF | 已評估不登記 | AQ4（組織資本，Eisfeldt & Papanikolaou 2013） | 第三十二輪：AQ2 |
| PS | Accounting | composite accounting | Piotroski | 2000 | JAR | 已評估不登記 | Piotroski F-score：9 個訊號是 A1、P2、AF2、AH4、AK4 等已知量的合成（資料理由已不在） | 第二十三輪：AF1、AF2（另外考慮過）；第三十輪：AN1 |
| RD | Accounting | R&D | Chan, Lakonishok and Sougiannis | 2001 | JF | 已評估不登記 | AQ1（研發費用對市值，Chan, Lakonishok & Sougiannis 2001） | 第三十二輪：AQ2 |
| realestate | Accounting | asset composition | Tuzel | 2010 | RFS | 已評估不登記 | 第五十一輪 A（不動產占總資產，Tuzel 2010） | 第五十一輪：沒有登記 |
| RevenueSurprise | Accounting | sales growth | Jegadeesh and Livnat | 2006 | JAE | 已評估不登記 | 月營收的營收意外、PEAD：X4 的變形 | 第八輪：Z1～Z4（另外考慮過） |
| roaq | Accounting | profitability | Balakrishnan, Bartov and Faurel | 2010 | JAE | 已評估不登記 | AV 的 `roa_4q`（淨利版 ROA，和 AB1 同一族） | 第三十六輪：沒有登記 |
| RoE | Accounting | profitability | Haugen and Baker | 1996 | JFE | 已評估不登記 | 淨利版的 ROE：AB1 的變形 | 第二十九輪：AM1（另外考慮過） |
| SP | Accounting | valuation | Barbee, Mukherji and Raines | 1996 | FAJ | 已評估不登記 | 營收股價比：價值族，X4、V3、A1 狀態已知；AV 的 `sales_price` | 第十七輪：A1～A3；第十八輪：G1、G2；第三十六輪：沒有登記 |
| SurpriseRD | Accounting | R&D | Eberhart, Maxwell and Siddique | 2004 | JF | 已評估不登記 | AQ3、AW1（研發大增之後，Eberhart, Maxwell & Siddique 2004） | 第三十二輪：AQ2；第三十六輪：沒有登記 |
| Tax | Accounting | other | Lev and Nissim | 2004 | AR | 已評估不登記 | 應稅所得對帳面所得（Lev & Nissim 2004）：和 N2 同一欄 | 第二十輪：AB1、AB2（另外考慮過） |
| AbnormalAccruals | Accounting | accruals | Xie | 2001 | AR | 同機制 | AF2（Jones 模型殘差的應計，只換應計的量法） | 第二十三輪：AF1、AF2 |
| AccrualsBM | Accounting | valuation | Bartov and Kim | 2004 | RFQA | 同機制 | AF1、AF2（高淨值比與低應計的交集，兩者都已登記） | 第二十三輪：AF1、AF2 |
| AM | Accounting | valuation | Fama and French | 1992 | JF | 同機制 | AF1（總資產對市值，價值族） | 第二十三輪：AF1、AF2 |
| BMdec | Accounting | valuation | Fama and French | 1992 | JF | 同機制 | AF1（只換市值的時點） | 第二十三輪：AF1、AF2 |
| BPEBM | Accounting | leverage | Penman, Richardson and Tuna | 2007 | JAR | 同機制 | AH1、AF1（淨值比的槓桿部分，Penman, Richardson & Tuna 2007） | 第二十五輪：AH1 |
| CashProd | Accounting | profitability alt | Chandrashekar and Rao | 2009 | WP | 同機制 | AF1、AG2（（市值 − 總資產）÷ 現金：價值族） | 第二十三輪：AF1、AF2；第二十四輪：AG2 |
| cfp | Accounting | valuation | Desai, Rajgopal, Venkatachalam | 2004 | AR | 同機制 | AG4（營業現金流對市值，只換分子的口徑） | 第二十四輪：AG2 |
| ChEQ | Accounting | investment | Lockwood and Prombutr | 2010 | JFR | 同機制 | A1、AF3（帳面權益成長） | 第十七輪：A1～A3；第二十三輪：AF1、AF2 |
| ChInvIA | Accounting | investment growth | Abarbanell and Bushee | 1998 | AR | 同機制 | AG3（產業調整的資本支出變化） | 第二十四輪：AG2 |
| ChNNCOA | Accounting | investment alt | Soliman | 2008 | AR | 同機制 | AF2、AM3（非流動營運資產淨額的變化，應計的組成） | 第二十三輪：AF1、AF2；第二十九輪：AM1 |
| ChNWC | Accounting | investment alt | Soliman | 2008 | AR | 同機制 | AF2、BE1（營運資金的變化，應計的組成） | 第四十四輪：沒有登記 |
| CompositeDebtIssuance | Accounting | external financing | Lyandres, Sun and Zhang | 2008 | RFS | 同機制 | AN3（負債發行） | 第三十輪：AN1 |
| DebtIssuance | Accounting | external financing | Spiess and Affleck-Graves | 1999 | JFE | 同機制 | AN3（發行負債的事件） | 第三十輪：AN1 |
| DelCOA | Accounting | investment alt | Richardson et al. | 2005 | JAE | 同機制 | AF2、BE3、BE4（流動營運資產的變化，應計的組成） | 第四十四輪：沒有登記 |
| DelCOL | Accounting | external financing | Richardson et al. | 2005 | JAE | 同機制 | AF2、BE5（流動營運負債的變化，應計的組成） | 第四十四輪：沒有登記 |
| DelDRC | Accounting | investment alt | Prakash and Sinha | 2013 | CAR | 同機制 | BM1（客戶預付類負債的年增；遞延收入只差科目口徑） | 第五十輪：BM1 |
| DelEqu | Accounting | investment | Richardson et al. | 2005 | JAE | 同機制 | A1（權益對資產的變化，來自增資與發放） | 第十七輪：A1～A3 |
| DelFINL | Accounting | external financing | Richardson et al. | 2005 | JAE | 同機制 | AN3（金融負債的變化） | 第三十輪：AN1 |
| DelLTI | Accounting | investment | Richardson et al. | 2005 | JAE | 同機制 | AF3（長期投資的變化：投資族） | 第二十三輪：AF1、AF2 |
| DelNetFin | Accounting | investment alt | Richardson et al. | 2005 | JAE | 同機制 | AN3（淨金融資產的變化） | 第三十輪：AN1 |
| DivYieldST | Accounting | valuation | Litzenberger and Ramaswamy | 1979 | JFE | 同機制 | W3（依過去的配息月份預期下個月除息） | 第六輪：W1～W4 |
| dNoa | Accounting | investment | Hirshleifer, Hou, Teoh, Zhang | 2004 | JAE | 同機制 | AM3、AF2（淨營運資產的變化＝累積應計的變化） | 第二十九輪：AM1 |
| EarningsConsistency | Accounting | earnings growth | Alwathainani | 2009 | BAR | 同機制 | D2、盈餘的穩定度（多年盈餘成長的一致性） | 第十九輪：D1、D2；第十六輪：N1～N3（另外考慮過） |
| EarnSupBig | Accounting | lead lag | Hou | 2007 | RFS | 同機制 | L4（產業內大公司領先小公司，Hou 2007） | 第十一輪：L1～L4 |
| EBM | Accounting | valuation | Penman, Richardson and Tuna | 2007 | JAR | 同機制 | AF1（淨值比的營運部分，Penman, Richardson & Tuna 2007） | 第二十五輪：AH1；第二十三輪：AF1、AF2 |
| EquityDuration | Accounting | valuation | Dechow, Sloan and Soliman | 2004 | RAS | 同機制 | AF1（權益存續期間：價值族） | 第二十三輪：AF1、AF2 |
| Frontier | Accounting | valuation | Nguyen and Swanson | 2009 | JFQA | 同機制 | AF1（淨值比對基本面迴歸的殘差：價值族，同 AK1、AG4 的前例） | 第二十七輪：沒有登記；第二十四輪：AG2 |
| grcapx | Accounting | investment growth | Anderson and Garcia-Feijoo | 2006 | JF | 同機制 | AG3（資本支出兩年成長） | 第二十四輪：AG2 |
| grcapx3y | Accounting | investment growth | Anderson and Garcia-Feijoo | 2006 | JF | 同機制 | AG3（資本支出三年成長） | 第二十四輪：AG2 |
| GrLTNOA | Accounting | investment | Fairfield, Whisenant and Yohn | 2003 | AR | 同機制 | AF3、AM3（長期營運資產淨額的成長） | 第二十三輪：AF1、AF2；第二十九輪：AM1 |
| GrSaleToGrInv | Accounting | sales growth | Abarbanell and Bushee | 1998 | AR | 同機制 | A4、G4、AG1（Lev & Thiagarajan／Abarbanell & Bushee 的存貨訊號） | 第十七輪：A1～A3；第十八輪：G1、G2；第十九輪：D1、D2 |
| IntanBM | Accounting | long term reversal | Daniel and Titman | 2006 | JF | 同機制 | W2（無形報酬＝過去 5 年報酬扣掉基本面成長的部分：長期反轉） | 第六輪：W1～W4 |
| IntanCFP | Accounting | long term reversal | Daniel and Titman | 2006 | JF | 同機制 | W2（同 IntanBM，換現金流） | 第六輪：W1～W4 |
| IntanEP | Accounting | long term reversal | Daniel and Titman | 2006 | JF | 同機制 | W2（同 IntanBM，換盈餘） | 第六輪：W1～W4 |
| IntanSP | Accounting | long term reversal | Daniel and Titman | 2006 | JF | 同機制 | W2（同 IntanBM，換營收） | 第六輪：W1～W4 |
| InvestPPEInv | Accounting | investment | Lyandres, Sun and Zhang | 2008 | RFS | 同機制 | AF3、AG3、AG1（PPE 與存貨的變化對資產） | 第二十三輪：AF1、AF2；第二十四輪：AG2 |
| InvGrowth | Accounting | profitability | Belo and Lin | 2012 | RFS | 同機制 | AG1（存貨成長率，只換分母） | 第二十四輪：AG2 |
| Leverage | Accounting | leverage | Bhandari | 1988 | JF | 同機制 | AV 的 `debt_price`、AH1（負債對市值：價值族與槓桿） | 第三十六輪：沒有登記；第二十五輪：AH1 |
| MeanRankRevGrowth | Accounting | sales growth | Lakonishok, Shleifer, Vishny | 1994 | JF | 同機制 | A2（長期營收成長的反向，Lakonishok, Shleifer & Vishny 1994） | 第十七輪：A1～A3 |
| MS | Accounting | composite accounting | Mohanram | 2005 | RAS | 同機制 | F-score 的成長股版（Mohanram G-score）：AB1、AF2、AQ2、AG3、AH3 的合成，廣告費另缺 | 第三十輪：AN1；第三十二輪：AQ2 |
| NetEquityFinance | Accounting | external financing | Bradshaw, Richardson, Sloan | 2006 | JAE | 同機制 | A1（股權淨融資；AN3 寫明股權那一半就是 A1） | 第三十輪：AN1 |
| NumEarnIncrease | Accounting | earnings growth | Loh and Warachka | 2012 | MS | 同機制 | D2（連續季年增，Loh & Warachka 2012；只差計數與門檻） | 第十九輪：D1、D2 |
| OperProf | Accounting | profitability | Fama and French | 2006 | JFE | 同機制 | AB1（營業利益對帳面權益：獲利能力換分母） | 第二十輪：AB1、AB2 |
| OScore | Accounting | default risk | Dichev | 1998 | JF | 同機制 | AK2（財務困境機率，同一機制） | 第二十七輪：沒有登記 |
| PayoutYield | Accounting | valuation | Boudoukh et al. | 2007 | JF | 同機制 | V3、淨發放殖利率（股利＋買回對市值） | 第五輪：V1～V3；第十八輪：G1、G2 |
| PctAcc | Accounting | accruals | Hafzalla, Lundholm, Van Winkle | 2011 | AR | 同機制 | AF2（應計除以盈餘絕對值，只換分母） | 第二十三輪：AF1、AF2 |
| PctTotAcc | Accounting | accruals | Hafzalla, Lundholm, Van Winkle | 2011 | AR | 同機制 | AF2、BE2（淨利版的總應計，只換分母） | 第二十三輪：AF1、AF2；第四十四輪：沒有登記 |
| RDcap | Accounting | asset composition | Li | 2011 | RFS | 同機制 | AQ2（研發資本對資產；AQ2 是近 4 季研發對資產） | 第三十二輪：AQ2 |
| ShareIss5Y | Accounting | external financing | Daniel and Titman | 2006 | JF | 同機制 | A1、D4（5 年窗口的淨增發） | 第十七輪：A1～A3；第十九輪：D1、D2 |
| ShareRepurchase | Accounting | payout indicator | Ikenberry, Lakonishok, Vermaelen | 1995 | JFE | 同機制 | X8（董事會決議買回庫藏股） | 第一輪：X1～X8 |
| tang | Accounting | asset composition | Hahn and Lee | 2009 | JF | 同機制 | AG2、第五十一輪 B（現金、應收、存貨、PPE 對總資產的加權和：已登記與已評估量的合成，同 AM4 的前例） | 第二十四輪：AG2；第五十一輪：沒有登記；第二十九輪：AM1 |
| TotalAccruals | Accounting | investment alt | Richardson et al. | 2005 | JAE | 同機制 | AF2、BE1（Richardson 等的總應計＝營運資金、非流動營運、金融三部分的變化） | 第二十三輪：AF1、AF2；第四十四輪：沒有登記 |
| VarCF | Accounting | cash flow risk | Haugen and Baker | 1996 | JFE | 同機制 | AH3（現金流波動小者先） | 第二十五輪：AH1 |
| XFIN | Accounting | external financing | Bradshaw, Richardson, Sloan | 2006 | JAE | 同機制 | AN3、A1（淨外部融資＝股權＋負債） | 第三十輪：AN1 |
| Activism1 | 13F | other | Cremers and Nair | 2005 | JF | 缺資料 | 反併購條款指數與 13F 機構大股東：台股沒有 | — |
| Activism2 | 13F | ownership | Cremers and Nair | 2005 | JF | 缺資料 | 公共退休基金的 13F 持股與治理指數：台股沒有（投信基金持股不是同一類股東） | — |
| RIO_Disp | 13F | short sale constraints | Nagel | 2005 | JFE | 缺資料 | 條件用分析師預估離散度：沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| BrandInvest | Accounting | investment alt | Belo, Lin and Vitorino | 2014 | RED | 缺資料 | 品牌資本要用多年的廣告費；廣告費沒有免費來源 | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| EarningsStreak | Accounting | earnings growth | Loh and Warachka | 2012 | MS | 缺資料 | 定義用 IBES 的共識預估算盈餘意外：沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| FR | Accounting | composite accounting | Franzoni and Marin | 2006 | JF | 缺資料 | 研究 DB 沒有確定福利計畫的欄（計畫資產、福利義務） | — |
| GrAdExp | Accounting | investment alt | Lou | 2014 | RFS | 缺資料 | 廣告費沒有免費來源（季度 XBRL 只有少數公司標記） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| OrderBacklog | Accounting | sales growth | Rajgopal, Shevlin, Venkatachalam | 2003 | RAS | 缺資料 | 未完成訂單金額沒有免費來源 | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| OrderBacklogChg | Accounting | accruals | Baik and Ahn | 2007 | Other | 缺資料 | 未完成訂單金額沒有免費來源 | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| PredictedFE | Accounting | earnings forecast | Frankel and Lee | 1998 | JAE | 缺資料 | 要分析師預估誤差估係數：沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| RDS | Accounting | composite accounting | Landsman et al. | 2011 | AR | 缺資料 | 研究 DB 沒有權益變動表的分項（股份基礎給付、買回與發行的權益交易）；其他綜合損益只在 `t163sb04`（存活者） | — |
| AnalystRevision | Analyst | earnings forecast | Hawkins, Chamberlin, Daniel | 1984 | FAJ | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| AnalystValue | Analyst | valuation | Frankel and Lee | 1998 | JAE | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| AOP | Analyst | other | Frankel and Lee | 1998 | JAE | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ChangeInRecommendation | Analyst | recommendation | Jegadeesh et al. | 2004 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ChForecastAccrual | Analyst | earnings forecast | Barth and Hutton | 2004 | RAS | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ChNAnalyst | Analyst | earnings event | Scherbina | 2008 | ROF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ConsRecomm | Analyst | recommendation | Barber et al. | 2001 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| CredRatDG | Analyst | other | Dichev and Piotroski | 2001 | JF | 缺資料 | 信用評等的歷史沒有免費來源（DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| DownRecomm | Analyst | earnings forecast | Barber et al. | 2001 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| EarningsForecastDisparity | Analyst | earnings forecast | Da and Warachka | 2011 | JFE | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ExclExp | Analyst | composite accounting | Doyle, Lundholm and Soliman | 2003 | RAS | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| FEPS | Analyst | profitability | Cen, Wei, and Zhang | 2006 | WP | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| fgr5yrLag | Analyst | earnings forecast | La Porta | 1996 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| ForecastDispersion | Analyst | volatility | Diether, Malloy and Scherbina | 2002 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| Recomm_ShortInterest | Analyst | recommendation | Drake, Rees and Swanson | 2011 | AR | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| REV6 | Analyst | earnings forecast | Chan, Jegadeesh and Lakonishok | 1996 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| sfe | Analyst | valuation | Elgers, Lo and Pfeiffer | 2001 | AR | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| UpRecomm | Analyst | earnings forecast | Barber et al. | 2001 | JF | 缺資料 | 沒有免費來源（分析師預估，DATA_SOURCES「評估過沒有免費來源的資料」） | —（DATA_SOURCES「評估過沒有免費來源的資料」） |
| RDAbility | Accounting | other | Cohen, Diether and Malloy | 2013 | RFS | 資料晚於 2017 年底 | 研發能力要用過去 8 年的研發與營收成長迴歸；研發費用 `rd_expense_ytd` 2013Q1 起，最早可得約 2021 年 | — |
| IO_ShortInterest | 13F | ownership | Asquith Pathak and Ritter | 2005 | JFE | 不適用 | 只有空方：高放空、低法人持股的股票之後較差（Asquith, Pathak & Ritter 2005）；和 B1 同一族 | 第九輪：B1～B3；第二十三輪：AF1、AF2 |
| RIO_MB | 13F | short sale constraints | Nagel | 2005 | JFE | 不適用 | 只有空方：機制是賣空限制讓低法人持股的股票高估（Nagel 2005）；用 `foreign_holdings_daily` 代替 13F 時，做多那一邊就是 AJ1（外資持股高者先） | 第二十六輪：AJ1 |
| RIO_Turnover | 13F | short sale constraints | Nagel | 2005 | JFE | 不適用 | 只有空方（同 RIO_MB）；做多那一邊就是 AJ1 | 第二十六輪：AJ1 |
| RIO_Volatility | 13F | short sale constraints | Nagel | 2005 | JFE | 不適用 | 只有空方（同 RIO_MB）；做多那一邊就是 AJ1 | 第二十六輪：AJ1 |
| ChAssetTurnover | Accounting | sales growth | Soliman | 2008 | AR | 候選 | — | — |
