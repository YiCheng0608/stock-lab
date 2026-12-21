import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { APP_ROUTES } from '../App'
import { VERSIONED_QUERY_ROOTS } from '../dataCache'
import type { CompareMetricId, CompareResponse } from '../types'
import { BASE, FIVE, TWO, fullMetrics, missing, response, stock, value } from './compare.fixtures'
import { COMPARE_BAD_REQUEST_TEXT, ComparePage, directoryPickPath, pickSuggestion } from './ComparePage'
import { AddToCompareLink, ComparePickBanner, carriedCompareKeys, withCompareColumn } from './AddToCompare'
import { CompareTable } from './CompareTable'
import { StockHeader } from '../stock/StockHeader'
import { AiPickList } from '../today/AiListSection'
import { aiPick } from '../today/today.fixtures'
import {
  COMPARE_MAX,
  METRIC_LABELS,
  addToComparePath,
  baseDateOptions,
  baseDateShiftText,
  comparePath,
  compareCountText,
  metricNote,
  metricTone,
  metricValueText,
  missingReasonText,
  parseStockKeys,
  removeFromComparePath,
  compareSourceLabel,
  sectionSources,
  selectedBaseDate,
  validAsOf,
  CLEAR_COMPARE_LABEL,
  RECENT_COMPARE_STORAGE_KEY,
  clearRecentCompare,
  parseRecentCompare,
  readRecentCompare,
  rememberCompare,
  rememberOpenedCompare,
} from './compare'

// The frontend ships no Node typings; scripts/ci-test.cjs runs this module under Node, so declare what it uses.
declare const require: (id: string) => unknown
declare const __dirname: string

// 個股比較 (Issue 1670; UI_COPY_SPEC 個股比較, DESIGN_SYSTEM §5.1 橫捲, §7 無資料): the URL selection, every value's text,
// each missing value's reason instead of 0, the section sources, and the page from a cached answer of 2 and 5 stocks.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const text = (markup: string) => markup.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const table = (data: CompareResponse) => renderToStaticMarkup(<StaticRouter location="/compare"><CompareTable data={data} onRemove={() => undefined} /></StaticRouter>)
const page = (location: string, cache: Array<[unknown[], unknown]> = []) => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  for (const [key, data] of cache) client.setQueryData(key, data)
  return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}><ComparePage /></StaticRouter></QueryClientProvider>)
}

// ---- the selection is the URL's ----
const keys = parseStockKeys('TWSE:2330, TPEx:6488,TWSE:2330,bad,:1,TWSE:,TWSE:2317,TWSE:2454,TWSE:0050,TWSE:2412')
check(keys.map((key) => `${key.exchange}:${key.symbol}`).join(',') === 'TWSE:2330,TPEx:6488,TWSE:2317,TWSE:2454,TWSE:0050', `parse keeps order, drops repeats and malformed parts, at most 5: ${JSON.stringify(keys)}`)
check(comparePath(keys.slice(0, 2)) === '/compare?stocks=TWSE:2330,TPEx:6488', comparePath(keys.slice(0, 2)))
check(comparePath(keys.slice(0, 2), '2026-12-01') === '/compare?stocks=TWSE:2330,TPEx:6488&as_of=2026-12-01', 'as_of rides along')
check(comparePath([]) === '/compare', 'no stocks, no query')
check(addToComparePath({ exchange: 'TWSE', symbol: '2317' }, keys.slice(0, 1)) === '/compare?stocks=TWSE:2330,TWSE:2317', 'add appends')
check(addToComparePath({ exchange: 'TWSE', symbol: '2330' }, keys.slice(0, 2)) === '/compare?stocks=TWSE:2330,TPEx:6488', 'a stock already there is not added twice')
check(addToComparePath({ exchange: 'TWSE', symbol: '9999' }, keys) === comparePath(keys), `a sixth stock changes nothing (max ${COMPARE_MAX})`)
check(addToComparePath({ exchange: 'TWSE', symbol: '2330' }) === '/compare?stocks=TWSE:2330', 'the entry starts a comparison')
check(removeFromComparePath({ exchange: 'TPEx', symbol: '6488' }, keys.slice(0, 3), '2026-12-01') === '/compare?stocks=TWSE:2330,TWSE:2317&as_of=2026-12-01', 'remove keeps the rest and the base date')
check(compareCountText(1).includes('再加 1 檔') && compareCountText(5).includes('上限 5 檔') && compareCountText(0).includes('加入比較'), 'the count line')
check(pickSuggestion('2330', [{ exchange: 'TWSE', symbol: '23301', name: 'x' }, { exchange: 'TWSE', symbol: '2330', name: '台積電' }])?.symbol === '2330', 'the exact code wins')
check(pickSuggestion('台積', [{ exchange: 'TWSE', symbol: '2330', name: '台積電' }])?.symbol === '2330', 'a lone suggestion is taken')
check(pickSuggestion('23', [{ exchange: 'TWSE', symbol: '2330', name: 'a' }, { exchange: 'TWSE', symbol: '2317', name: 'b' }]) === null, 'an ambiguous code takes none')

// ---- values: unit in the row name, numbers only in the cell ----
const full = fullMetrics(1)
const shown = (id: CompareMetricId) => metricValueText(id, full[id])
check(shown('rs_market_20d') === '+3.21' && shown('rs_group_20d') === '-1.05' && shown('change_1d') === '+1.42' && shown('return_20d') === '+8.15', 'returns as signed % with two decimals')
check(shown('volume_ratio_20d') === '1.37' && shown('pe_ratio') === '22.45' && shown('pb_ratio') === '6.12', 'ratios with two decimals')
check(shown('dividend_yield') === '1.53' && shown('revenue_yoy') === '+25.3', `yield %, revenue YoY one decimal: ${shown('dividend_yield')} ${shown('revenue_yoy')}`)
check(shown('volatility_20d') === '28.4' && shown('max_drawdown_60d') === '-9.21', 'risk')
check(shown('institutional_net_1d') === '+1,234' && shown('institutional_net_5d') === '-5,678', `shares to signed lots: ${shown('institutional_net_1d')} ${shown('institutional_net_5d')}`)
check(metricValueText('institutional_net_1d', value(1_234_000, 'unknown')) === null, 'an unverified chip source shows no number')
check(METRIC_LABELS.institutional_net_1d === '法人買賣超（張）' && METRIC_LABELS.dividend_yield === '殖利率（%）', 'row names carry the unit')
check(metricTone('change_1d', full.change_1d) === 'up' && metricTone('rs_group_20d', full.rs_group_20d) === 'down' && metricTone('pe_ratio', full.pe_ratio) === null, 'red up, green down only on changes')
check(metricTone('change_1d', value(0.00001, 'twse')) === null, 'a change that rounds to 0.00 is not coloured')
check(metricValueText('return_20d', value(0, 'twse')) === '0.00', 'a real 0 is shown as 0.00')
check(metricNote('revenue_yoy', full.revenue_yoy, BASE) === '2026 年 11 月', 'the revenue month under its value')
check(metricNote('rs_group_20d', full.rs_group_20d, BASE) === '半導體業', 'the industry under the relative strength')
check(metricNote('pe_ratio', value(10, 'twse_bwibbu_d', { as_of: '2026-12-17' }), BASE) === '資料 2026/12/17', 'a date other than the base date is written')
check(metricNote('pe_ratio', full.pe_ratio, BASE) === null, 'the base date is not repeated')

// ---- missing: 「—」 and the reason, never 0 ----
const reasons: Array<[CompareMetricId, Parameters<typeof missing>, string]> = [
  ['return_20d', ['not_found'], '查無此股票'],
  ['return_20d', ['halted'], '停牌：基準日暫停交易'],
  ['return_20d', ['not_listed'], '基準日尚未上市'],
  ['return_20d', ['no_bar'], '基準日無成交資料'],
  ['return_20d', ['new_listing', { need: 21, have: 4 }], '新上市：需要 21 個交易日，上市以來 4 日'],
  // Listed on the base date: one session, two needed for a change; no 「未滿 1 日（現有 1 日）」.
  ['change_1d', ['new_listing', { need: 2, have: 1 }], '新上市：需要 2 個交易日，上市以來 1 日'],
  ['return_20d', ['no_base_date'], '基準日（含）以前沒有加權指數日線'],
  ['institutional_net_5d', ['new_listing'], '新上市：上市未滿 5 個交易日'],
  ['revenue_yoy', ['new_listing'], '新上市：尚未有已公布的月營收'],
  ['volatility_20d', ['short_history', { need: 21, have: 15 }], '日線不足：需要 21 根，現有 15 根'],
  ['max_drawdown_60d', ['window_gap', { missing: 2, sessions: 61 }], '區間內有 2 個交易日無日線'],
  ['rs_market_20d', ['taiex_missing'], '加權指數區間日線不足'],
  ['revenue_yoy', ['not_applicable'], 'ETF 不申報月營收，不適用'],
  ['pe_ratio', ['not_applicable'], 'ETF 沒有本益比、股價淨值比與殖利率，不適用'],
  ['rs_group_20d', ['no_group'], '未歸入產業族群'],
  ['rs_group_20d', ['group_not_scored', { group_name: '其他業' }], '其他業基準日未計分'],
  ['pe_ratio', ['source_blank'], '來源未提供（虧損或無盈餘時交易所不計算）'],
  ['pb_ratio', ['source_blank'], '來源未提供'],
  ['institutional_net_1d', ['not_published'], '未記錄：來源未公布或尚未收集'],
  ['institutional_net_5d', ['not_published', { missing: 2, sessions: 5 }], '近 5 日有 2 日未記錄'],
  ['revenue_yoy', ['not_published'], '未記錄：基準日以前沒有已公布的月營收'],
]
for (const [id, args, expected] of reasons) {
  const metric = missing(...args)
  check(metricValueText(id, metric) === null, `${id} ${args[0]} has no number`)
  check(missingReasonText(id, metric) === expected, `${id} ${args[0]}: ${missingReasonText(id, metric)}`)
}

// ---- the sources: each section names its own, once ----
check(sectionSources(TWO.items, ['rs_market_20d', 'rs_group_20d']).join('、') === '臺灣證券交易所、臺灣證券交易所 加權指數、族群分數（系統計算）', `relative strength sources: ${sectionSources(TWO.items, ['rs_market_20d', 'rs_group_20d']).join('、')}`)
check(sectionSources(TWO.items, ['pe_ratio', 'pb_ratio', 'dividend_yield']).join('|') === '臺灣證券交易所 本益比、殖利率及股價淨值比', 'valuation source once, its name kept whole')
check(sectionSources([stock('TWSE', '1', 'x', { pe_ratio: value(1, 'twse_bwibbu_d') }), stock('TPEx', '2', 'y', { pe_ratio: value(1, 'tpex_pe_qry_date') })], ['pe_ratio']).join('|') === '臺灣證券交易所 本益比、殖利率及股價淨值比|證券櫃檯買賣中心 本益比、殖利率及股價淨值比', 'two exchanges: two names, neither cut at its 、')
check(compareSourceLabel('tpex_index_ohlcv') === '證券櫃檯買賣中心' && compareSourceLabel('mystery') === 'mystery', 'an unlisted exchange feed by its exchange')
check(sectionSources([stock('TWSE', '1', 'x', { pe_ratio: missing('not_published') })], ['pe_ratio']).length === 0, 'a missing value names no source')

// ---- the base date picker ----
check(baseDateOptions(TWO).map((option) => option.label).join('|') === '最新（2026/12/18）|2026/12/17|2026/12/16|2026/12/15|2026/12/12', 'latest first, then the sessions')
check(selectedBaseDate(TWO) === '' && selectedBaseDate({ ...TWO, as_of: '2026-12-16' }) === '2026-12-16', 'the select value')
check(baseDateOptions({ ...TWO, as_of: '2026-10-01' }).some((option) => option.value === '2026-10-01'), 'an older base date from the URL stays selectable')
check(baseDateShiftText({ as_of: '2026-12-12', requested_as_of: '2026-12-13' }) === '2026/12/13 不是交易日或晚於最新資料，以前一個交易日 2026/12/12 為基準日。', 'a non-session day says which session is used')
check(baseDateShiftText({ as_of: '2026-12-12', requested_as_of: '2026-12-12' }) === null, 'a session says nothing')

// ---- the table: two stocks, one missing values ----
const two = table(TWO)
const twoText = text(two)
check((two.match(/data-metric="/g) ?? []).length === 13, 'thirteen value rows')
check(['相對強弱', '量價', '籌碼', '營收', '估值', '風險'].every((label) => two.includes(`<b>${label}</b>`)), 'six section title rows')
check(two.includes('data-stock="TWSE:2330"') && two.includes('data-stock="TWSE:0050"') && two.indexOf('data-stock="TWSE:2330"') < two.indexOf('data-stock="TWSE:0050"'), 'a column per stock in URL order')
check(two.includes('href="/stocks/TWSE/2330"'), 'the stock heads link to the stock page')
check(twoText.includes('ETF 不申報月營收，不適用') && (two.match(/data-reason="not_applicable"/g) ?? []).length === 5, 'the ETF says why for its five missing values')
check(!/>0(?:\.0+)?</.test(two), 'no missing value is drawn as 0')
check(two.includes('compare-value tone-up">+3.21') && two.includes('compare-value tone-down">-1.05'), 'changes are red up, green down')
check(twoText.includes('「—」表示無資料'), 'the note says what 「—」 is')
check(twoText.includes('來源：公開資訊觀測站 月營收'), 'the revenue source in its section title')
check(twoText.includes('來源：臺灣證券交易所；臺灣證券交易所 加權指數；族群分數（系統計算）'), 'sources apart by 「；」, so a name with 「、」 reads whole')
check(two.includes('從比較移除 2330'), 'each column can be removed')

// ---- five stocks: new listing, halted ----
const five = table(FIVE)
const fiveText = text(five)
check((five.match(/data-stock="/g) ?? []).length === 5, 'five columns')
check(fiveText.includes('新上市：需要 21 個交易日，上市以來 4 日') && fiveText.includes('其他業基準日未計分'), 'the new listing says why')
check((five.match(/data-reason="halted"/g) ?? []).length === 12, `the halted stock: 12 values say 停牌, its revenue stays: ${(five.match(/data-reason="halted"/g) ?? []).length}`)

// ---- the page, from a cached answer ----
const twoPage = page('/compare?stocks=TWSE:2330,TWSE:0050', [[['compare', 'TWSE:2330,TWSE:0050', ''], TWO]])
check(text(twoPage).includes('同基準日比較') && twoPage.includes('compare-table') && twoPage.includes('最新（2026/12/18）'), 'the page draws the table and the base date')
check(text(twoPage).includes('不排名、不建議哪一檔較好'), 'no recommendation')
const fivePage = page('/compare?stocks=TWSE:2330,TWSE:2317,TWSE:0050,TPEx:6999,TWSE:2400', [[['compare', 'TWSE:2330,TWSE:2317,TWSE:0050,TPEx:6999,TWSE:2400', ''], FIVE]])
check(fivePage.includes('上限 5 檔') && fivePage.includes('disabled'), 'five stocks: the add box is closed')
const onePage = page('/compare?stocks=TWSE:2330')
check(text(onePage).includes('再加 1 檔就能比較') && !onePage.includes('compare-table') && !onePage.includes('aria-busy'), 'one stock: no request, the hint')
// A base date that is not a day is not asked for: the page says so and links to the latest (PR 1689 review 6).
check(validAsOf('2026-12-01') && !validAsOf('2026-02-30') && !validAsOf('20261201') && !validAsOf('x'), 'a base date is a calendar day')
const badDate = page('/compare?stocks=TWSE:2330,TWSE:0050&as_of=2026-02-30')
check(text(badDate).includes(COMPARE_BAD_REQUEST_TEXT) && text(badDate).includes('基準日「2026-02-30」不是日期') && badDate.includes('href="/compare?stocks=TWSE:2330,TWSE:0050"') && !badDate.includes('aria-busy') && !text(badDate).includes('重試'), 'a bad base date: why, and the latest, not a retry')
const loading = page('/compare?stocks=TWSE:2330,TWSE:2317')
check(loading.includes('比較資料載入中') && loading.includes('同基準日比較'), 'loading: the card and the add box draw, the table waits')
const shifted = page('/compare?stocks=TWSE:2330,TWSE:0050&as_of=2026-12-13', [[['compare', 'TWSE:2330,TWSE:0050', '2026-12-13'], response(TWO.items, { as_of: '2026-12-12', requested_as_of: '2026-12-13' })]])
check(text(shifted).includes('以前一個交易日 2026/12/12 為基準日'), 'the page says which session it used')

// ---- wiring ----
check(APP_ROUTES.some((route) => route.path === '/compare'), 'the /compare route')
check(VERSIONED_QUERY_ROOTS.has('compare'), 'the compare answer is a shared, versioned one (docs/spec/api_cache.md)')

// ---- the entries: one link, adding to the comparison the page carries ----
const banner = (location: string) => text(renderToStaticMarkup(<StaticRouter location={location}><ComparePickBanner /></StaticRouter>))
const entry = (location: string) => renderToStaticMarkup(<StaticRouter location={location}><AddToCompareLink exchange="TWSE" symbol="2317" /></StaticRouter>)
check(entry('/stocks').includes('href="/compare?stocks=TWSE:2317"') && text(entry('/stocks')) === '加入比較', 'from a page without a comparison: a new one')
check(entry('/stocks?compare=TWSE:2330').includes('href="/compare?stocks=TWSE:2330,TWSE:2317"'), 'from the directory opened by the compare page: added to it')
check(text(entry('/stocks?compare=TWSE:2330,TWSE:2317')) === '已在比較', 'a stock already in it says so')
check(carriedCompareKeys('?compare=TWSE:2330,bad').length === 1, 'the carried keys are parsed like ?stocks=')
check(directoryPickPath([{ exchange: 'TWSE', symbol: '2330' }]) === '/stocks?compare=TWSE:2330' && directoryPickPath([]) === '/stocks', 'the compare page opens the directory with its stocks')
// The base date goes to the directory and back (PR 1689 review 3): 加入比較 and 回到比較 keep it.
check(directoryPickPath([{ exchange: 'TWSE', symbol: '2330' }], '2026-12-01') === '/stocks?compare=TWSE:2330&compare_as_of=2026-12-01', 'the directory link carries the base date')
const datedPage = page('/compare?stocks=TWSE:2330,TWSE:0050&as_of=2026-12-01')
check(datedPage.includes('href="/stocks?compare=TWSE:2330,TWSE:0050&amp;compare_as_of=2026-12-01"'), 'an earlier base date goes with the directory link')
check(entry('/stocks?compare=TWSE:2330&compare_as_of=2026-12-01').includes('href="/compare?stocks=TWSE:2330,TWSE:2317&amp;as_of=2026-12-01"'), '加入比較 from the directory keeps the base date')
check(banner('/stocks?compare=TWSE:2330&compare_as_of=2026-12-01').length > 0 && renderToStaticMarkup(<StaticRouter location="/stocks?compare=TWSE:2330&compare_as_of=2026-12-01"><ComparePickBanner /></StaticRouter>).includes('href="/compare?stocks=TWSE:2330&amp;as_of=2026-12-01"'), '回到比較 keeps the base date')
// A full comparison takes no sixth stock: the entry says so instead of a link that changes nothing.
const full5 = '/stocks?compare=TWSE:1,TWSE:2,TWSE:3,TWSE:4,TWSE:5'
check(text(entry(full5)) === '已滿 5 檔' && !entry(full5).includes('href='), 'five chosen: 已滿 5 檔, not a link')
check(text(renderToStaticMarkup(<StaticRouter location={full5}><AddToCompareLink exchange="TWSE" symbol="1" /></StaticRouter>)) === '已在比較', 'a chosen stock still says 已在比較')
check(twoPage.includes('href="/stocks?compare=TWSE:2330,TWSE:0050"') && !fivePage.includes('從個股目錄挑選'), 'the directory link, not at five stocks')

// The directory changes only while picking (?compare=…): one more column and a line back to the comparison.
type DirRow = { instrument: { exchange: string; symbol: string } }
const base: Array<{ key: string; header: string; cell: (row: DirRow) => string }> = [{ key: 'symbol', header: '代號', cell: (row) => row.instrument.symbol }]
check(withCompareColumn(base, null) === base && withCompareColumn(base, '') === base, 'no comparison carried: the directory columns as they are')
check(withCompareColumn(base, 'TWSE:2330').map((column) => column.header).join('|') === '代號|比較', 'picking: a 比較 column')
check(banner('/stocks') === '' && banner('/stocks?compare=TWSE:2330').includes('已選 1 檔') && banner('/stocks?compare=TWSE:2330').includes('回到比較'), 'the picking line')
check(renderToStaticMarkup(<StaticRouter location="/stocks"><AddToCompareLink exchange="TWSE" symbol="2330" pickOnly /></StaticRouter>) === '', 'a directory card draws no entry unless picking')

// ---- 最近一次的比較 (Issue 1725): 「加入比較」 adds to the comparison this browser remembers ----
// The browser's localStorage, faked: Node has none, so the entries read this one while the block runs.
const stored = new Map<string, string>()
const fakeStorage = {
  getItem: (key: string) => stored.get(key) ?? null,
  setItem: (key: string, value: string) => { stored.set(key, String(value)) },
  removeItem: (key: string) => { stored.delete(key) },
}
const globalStore = globalThis as { localStorage?: unknown }
const hadStorage = Object.prototype.hasOwnProperty.call(globalStore, 'localStorage')
const previousStorage = globalStore.localStorage
globalStore.localStorage = fakeStorage
try {
  const client = () => new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  const stockPage = (symbol: string) => renderToStaticMarkup(<StaticRouter location={`/stocks/TWSE/${symbol}`}><StockHeader symbol={symbol} name="鴻海" exchange="TWSE" typeLabel="股票" dailyBars={[]} /></StaticRouter>)
  const aiList = (symbol: string) => renderToStaticMarkup(<QueryClientProvider client={client()}><StaticRouter location="/"><AiPickList picks={[aiPick(1, { symbol, exchange: 'TWSE' })]} /></StaticRouter></QueryClientProvider>)
  const href = (markup: string) => /class="compare-entry[^"]*"[^>]*href="([^"]*)"|href="([^"]*)"[^>]*class="compare-entry/.exec(markup)?.slice(1).find(Boolean)?.replace(/&amp;/g, '&') ?? null
  const entryText = (markup: string) => text(/<(?:a|span)[^>]*data-compare-entry="[^"]*"[^>]*>[^<]*<\/(?:a|span)>/.exec(markup)?.[0] ?? '')

  // AC-1: a comparison of 2 on an earlier base date, then 加入比較 on a stock page: 3 stocks, the same base date.
  rememberOpenedCompare('?stocks=TWSE:2330,TWSE:0050&as_of=2026-12-01')
  check(readRecentCompare()?.keys.length === 2 && readRecentCompare()?.asOf === '2026-12-01', `opening /compare?stocks=… remembers it: ${stored.get(RECENT_COMPARE_STORAGE_KEY)}`)
  check(href(stockPage('2317')) === '/compare?stocks=TWSE:2330,TWSE:0050,TWSE:2317&as_of=2026-12-01', `the stock page adds to the remembered comparison: ${href(stockPage('2317'))}`)
  check(href(aiList('2317')) === '/compare?stocks=TWSE:2330,TWSE:0050,TWSE:2317&as_of=2026-12-01', `the AI list adds to it too: ${href(aiList('2317'))}`)
  check(entryText(stockPage('2330')) === '已在比較' && entryText(aiList('0050')) === '已在比較', 'a stock already in it says 已在比較')
  rememberOpenedCompare('?stocks=TWSE:1,TWSE:2,TWSE:3,TWSE:4,TWSE:5')
  check(entryText(stockPage('2317')) === '已滿 5 檔' && href(stockPage('2317')) === null && !stockPage('2317').includes('href="/compare'), 'five remembered: 已滿 5 檔, not a link')
  check(entryText(aiList('2317')) === '已滿 5 檔' && !aiList('2317').includes('href="/compare'), 'the AI list: 已滿 5 檔, not a link')
  check(entryText(stockPage('3')) === '已在比較', 'a remembered stock among five still says 已在比較')
  check(readRecentCompare()?.asOf === null, 'a comparison without a base date remembers none')

  // AC-2: the URL's comparison wins over the remembered one (a shared link opens its own stocks).
  rememberOpenedCompare('?stocks=TWSE:2330,TWSE:0050&as_of=2026-12-01')
  check(entry('/stocks?compare=TWSE:2412&compare_as_of=2026-11-20').includes('href="/compare?stocks=TWSE:2412,TWSE:2317&amp;as_of=2026-11-20"'), 'the carried comparison, not the remembered one')
  const shared = page('/compare?stocks=TWSE:2330,TWSE:0050', [[['compare', 'TWSE:2330,TWSE:0050', ''], TWO]])
  rememberOpenedCompare('?stocks=TWSE:1,TWSE:2,TWSE:3&as_of=2026-11-02')
  const sharedAgain = page('/compare?stocks=TWSE:2330,TWSE:0050', [[['compare', 'TWSE:2330,TWSE:0050', ''], TWO]])
  check(sharedAgain === shared && sharedAgain.includes('data-stock="TWSE:2330"') && !sharedAgain.includes('data-stock="TWSE:1"'), 'a shared link draws the link\'s stocks, whatever is remembered')
  rememberOpenedCompare('?stocks=TWSE:2330,TWSE:0050')
  check(readRecentCompare()?.keys.map((key) => key.symbol).join(',') === '2330,0050', 'opening the shared link makes it the remembered one')
  rememberOpenedCompare('')
  check(readRecentCompare()?.keys.length === 2, '/compare without stocks leaves the remembered one alone')

  // AC-2: cleared, 加入比較 starts a comparison of that one stock; the compare page offers the clear.
  check(text(sharedAgain).includes(CLEAR_COMPARE_LABEL) && sharedAgain.includes('compare-clear'), 'the compare page has the clear button')
  check(text(page('/compare')).includes(CLEAR_COMPARE_LABEL), 'a remembered comparison can be cleared from /compare too')
  clearRecentCompare()
  check(!stored.has(RECENT_COMPARE_STORAGE_KEY) && readRecentCompare() === null, 'cleared: nothing remembered')
  check(href(stockPage('2317')) === '/compare?stocks=TWSE:2317' && entryText(stockPage('2317')) === '加入比較', 'after clearing, 加入比較 opens only that stock')
  check(!text(page('/compare')).includes(CLEAR_COMPARE_LABEL), 'nothing chosen or remembered: no clear button')
  rememberOpenedCompare('?stocks=TWSE:2317')
  check(href(stockPage('2330')) === '/compare?stocks=TWSE:2317,TWSE:2330', 'a comparison of one is remembered, so the next 加入比較 makes two')

  // AC-2: an unreadable entry counts as none, the pages draw.
  const bad = ['not json', '[]', 'null', '42', '{}', '{"stocks":5}', '{"stocks":""}', '{"stocks":"TWSE:2330,bad"}', '{"stocks":"TWSE:2330","as_of":"2026-02-30"}', '{"stocks":"TWSE:2330","as_of":7}', '{"stocks":"TWSE:1,TWSE:2,TWSE:3,TWSE:4,TWSE:5,TWSE:6"}']
  for (const raw of bad) {
    check(parseRecentCompare(raw) === null, `unreadable as none: ${raw}`)
    stored.set(RECENT_COMPARE_STORAGE_KEY, raw)
    let drawn = ''
    try { drawn = stockPage('2317') + aiList('2317') + page('/compare') } catch (error) { failures.push(`${raw}: ${String(error)}`) }
    check(href(drawn) === '/compare?stocks=TWSE:2317', `${raw}: the entry starts a new comparison`)
  }
  check(parseRecentCompare('{"stocks":"TWSE:2330,TPEx:6488","as_of":null}')?.keys.length === 2, 'what rememberCompare writes reads back')
  // A storage that throws (a private window, storage turned off) is none too.
  const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('denied') }, removeItem: () => { throw new Error('denied') } }
  check(readRecentCompare(throwing) === null, 'a refusing storage reads as none')
  rememberCompare([{ exchange: 'TWSE', symbol: '2330' }], null, throwing)
  clearRecentCompare(throwing)
  globalStore.localStorage = throwing
  let refused = ''
  try { refused = stockPage('2317') } catch (error) { failures.push(`refusing storage: ${String(error)}`) }
  check(href(refused) === '/compare?stocks=TWSE:2317', 'a refusing storage: the entry still works, a new comparison')
  globalStore.localStorage = fakeStorage
  clearRecentCompare()

  // AC-3: only this browser holds it: the request is the URL's stocks, and nothing that talks to the server reads it.
  const fs = require('node:fs') as { readFileSync(file: string, encoding: 'utf8'): string }
  const path = require('node:path') as { join(...parts: string[]): string }
  const apiSource = fs.readFileSync(path.join(__dirname, '..', 'api.ts'), 'utf8')
  check(!apiSource.includes('localStorage') && !apiSource.includes(RECENT_COMPARE_STORAGE_KEY), 'api.ts never reads the remembered comparison')
  const pageSource = fs.readFileSync(path.join(__dirname, 'ComparePage.tsx'), 'utf8')
  check(/getCompare\(keys\.map\(stockKeyText\), asOf \|\| undefined/.test(pageSource), 'the compare request is the URL\'s stocks and base date')
} finally {
  if (hadStorage) globalStore.localStorage = previousStorage
  else delete globalStore.localStorage
}

if (failures.length) throw new Error(`compare: ${failures.length}/${checks} checks failed\n${failures.join('\n')}`)
console.log(`compare ${checks} checks passed`)
