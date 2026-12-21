import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider, QueryObserver, type Query } from '@tanstack/react-query'

import * as AppModule from '../App'
import { MAIN_NAV } from '../components/Navbar'
import { PageDateContext } from '../components/pageDate'
import type { HomeSummary, IndexRow, MarketOverview, StockBarRow, StockBarsResponse, TaiexMa60 } from '../types'
import { overviewBoth, overviewNone, overviewTwseOnly } from '../today/today.fixtures'
import { removedCopyIn } from '../removedCopy.fixtures'
import { CLOSE_ONLY_NOTE, STOCK_BARS_LIMIT, axisDigits, buildBarsChartOption, chartLayout, isCloseOnlySeries, priceDigits, readChartTheme } from '../stock/stockBars'
import { IndexTablePanel, IndexTableView, MarketChartView, MarketOverviewPanel, MarketOverviewView } from './MarketViews'
import { MarketPage } from './MarketPage'
import { MarketRoute } from '../App'
import { createQueryClient } from '../dataCache'
import { indexRows, overviewWithIndexes } from './market.fixtures'
import {
  INDEX_SOURCE_NOTE, INDEX_SPECS, TAIEX, TAIFEX_ATTRIBUTION,
  chartTitle, collectedSinceText, futuresLatestText, indexMa60Cell, indexSearch, indexTableNotes, marketOverviewNotes, selectedIndex,
  summaryItems,
} from './marketOverview'

// The frontend ships no Node typings; scripts/ci-test.cjs runs this module under Node, so declare what it uses.
declare const require: (id: string) => unknown
declare const __dirname: string
const fs = require('node:fs') as { readFileSync(file: string, encoding: 'utf8'): string }
const path = require('node:path') as { join(...parts: string[]): string }

// 大盤 page (/market, Issue 549/552/547/561/564; PRODUCT_SPEC §2, DESIGN_SYSTEM §4/§5/§6, UI_COPY_SPEC §11): navigation, the
// page with data (the overview, the index table and the shared daily K chart), selecting a row, and the states without
// data. Failures are listed together.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/\s+/g, ' ')
const count = (html: string, part: string) => html.split(part).length - 1
const slice = (markup: string, start: string, end: string) => {
  const from = markup.indexOf(start)
  return from < 0 ? '' : markup.slice(from, markup.indexOf(end, from + start.length))
}

function render(location: string, element: ReactElement, client = new QueryClient()): string {
  try {
    return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element}</StaticRouter></QueryClientProvider>)
  } catch (error) {
    checks++
    failures.push(`${location}: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
    return ''
  }
}

// The host elements of a tree without hooks, function components called in place: the static markup drops event
// handlers, so a row's onClick is read and called from here (the tests run without a DOM).
type Host = { type: string; props: Record<string, unknown> }
function hosts(node: ReactNode, found: Host[] = []): Host[] {
  if (Array.isArray(node)) { node.forEach((child) => hosts(child, found)); return found }
  if (!isValidElement(node)) return found
  const props = node.props as Record<string, unknown>
  if (typeof node.type === 'function') return hosts((node.type as (props: unknown) => ReactNode)(props), found)
  if (typeof node.type === 'string') found.push({ type: node.type, props })
  hosts(props.children as ReactNode, found)
  return found
}

// Real daily K bars (Issue 552): open below the close, a range around both, volume in shares.
const bar = (date: string, close: number | null, extra: Partial<StockBarRow> = {}): StockBarRow =>
  ({ date, open: close == null ? null : close - 20, high: close == null ? null : close + 35.5, low: close == null ? null : close - 60.25, close, volume: 19_339_729_647, source: 'twse_index_ohlcv', is_suspended: false, bar_count: null, reasons: {}, ...extra })

function taiexBars(rows: StockBarRow[], extra: Partial<StockBarsResponse> = {}): StockBarsResponse {
  return {
    instrument: { id: 9, exchange: 'TWSE', symbol: 'TAIEX', name: '發行量加權股價指數', instrument_type: 'index' },
    interval: 'day',
    limit: STOCK_BARS_LIMIT,
    count: rows.length,
    data_as_of: rows.length ? rows[rows.length - 1].date : null,
    sources: [...new Set(rows.map((row) => row.source ?? ''))].filter(Boolean),
    indicators: { formula_version: 'indicators/v1', price_basis: 'as_of_date_raw_basis/v4', parameters: {}, required_bars: {}, fields: [], source: 'technical_indicators', computed_at: null },
    bars: rows,
    ...extra,
  }
}

const dateOf = (i: number) => new Date(Date.UTC(2026, 8, 1) + i * 86400000).toISOString().slice(0, 10)
const days = Array.from({ length: 40 }, (_, i) => bar(dateOf(i), 45000 + i * 25.5))
days[days.length - 1] = bar('2026-10-22', 46041.43)
const fullBars = taiexBars(days)
const tpexBars: StockBarsResponse = {
  ...taiexBars(days.map((row, i) => ({ ...row, open: 300 + i, high: 302 + i, low: 299 + i, close: 301 + i, volume: 1_069_692_000, source: 'tpex_index_ohlcv' }))),
  instrument: { id: 10, exchange: 'TPEx', symbol: 'TPEX', name: '櫃買指數', instrument_type: 'index' },
}
// TX from the first collects only: 12 sessions, so fewer than the limit (UI_COPY_SPEC §11 「自 … 起收集」); futDataDown
// rows before the OpenAPI ones (Issue 590), as in the production DB.
const txRows = Array.from({ length: 12 }, (_, i) => bar(dateOf(28 + i), 46000 + i * 10, { open: 45990 + i * 10, high: 46100 + i * 10, low: 45900 + i * 10, volume: 143277, source: i < 6 ? 'taifex_futdatadown' : 'taifex_daily_futures', contract_month: i < 6 ? '202609' : '202610', open_interest: 125000 + i, settlement_price: 45995 + i * 10 }))
const txBars: StockBarsResponse = { ...taiexBars(txRows), instrument: { id: 11, exchange: 'TAIFEX', symbol: 'TX', name: '臺股期貨近月', instrument_type: 'futures' } }
// A close-only series (the chart's close line, DESIGN_SYSTEM §6); the page no longer shows one (Issue 633), the chart
// still supports it.
const fredRows = days.map((row) => ({ ...row, open: null, high: null, low: null, volume: null, source: 'fred_close', price_reason: 'source_missing_ohlc' }))
const fredBars: StockBarsResponse = { ...taiexBars(fredRows), instrument: { id: 14, exchange: 'US', symbol: 'SPX', name: 'S&P 500', instrument_type: 'index' } }

const spec = (key: string) => INDEX_SPECS.find((item) => item.key === key) ?? TAIEX
const chart = (key: string, data: StockBarsResponse | undefined, extra: { loading?: boolean; error?: unknown; row?: IndexRow | null; interval?: 'day' | 'week' } = {}) =>
  <MarketChartView spec={spec(key)} row={extra.row ?? null} interval={extra.interval ?? 'day'} onIntervalChange={() => {}} data={data} loading={extra.loading ?? false} error={extra.error ?? null} />

// ---- navigation: 大盤 right after 今日名單, the /market route renders this page ----
const nav = MAIN_NAV.map((item) => `${item.to} ${item.label}`)
check(nav[0] === '/ 今日名單' && nav[1] === '/market 大盤' && nav.length === 6, `MAIN_NAV: 大盤 is second of six, got ${JSON.stringify(nav)}`)
const routes = (AppModule as Record<string, unknown>).APP_ROUTES as ReadonlyArray<{ path: string; element: ReactElement }> | undefined
// Issue 1666: /market is its own script (App.tsx MarketRoute); the route table holds the loader, whose module is MarketPage.
check(routes?.find((route) => route.path === '/market')?.element.type === MarketRoute, '/market route loads MarketPage on demand (MarketRoute)')
const App = (AppModule as Record<string, unknown>).default as () => ReactElement
// Before its script arrives the route draws the page skeleton, not a 404.
const loadingShell = render('/market', <App />)
check(!loadingShell.includes('找不到此頁') && loadingShell.includes('aria-busy="true"'), `/market before its script loads: a skeleton, not a 404: ${text(loadingShell).slice(0, 200)}`)
const routeChecks = (async () => {
  check(await MarketRoute.preload() === MarketPage, '/market route loads MarketPage')
  const shell = render('/market', <App />)
  check(!shell.includes('找不到此頁') && shell.includes('<h1>大盤</h1>'), `/market is not a 404 and its title is 大盤: ${text(shell).slice(0, 200)}`)
  check(/<a[^>]*class="active"[^>]*href="\/market"[^>]*>大盤<\/a>|<a[^>]*href="\/market"[^>]*class="active"[^>]*>大盤<\/a>|aria-current="page"[^>]*href="\/market"|href="\/market"[^>]*aria-current="page"/.test(shell), '/market: the navbar marks 大盤 as the current page')
})()

// ---- the page with data: 大盤概況 → 指數總表 → the shared chart (加權指數 by default) ----
// Issue 1723: the overview and the table read /home/summary on the home page's query key (the old page read ['dashboard']
// and drew a skeleton from this cache).
// The whole summary (the home page reads its header fields too, in the fake-API checks below).
const summary: HomeSummary = {
  as_of: '2026-10-22', mode: 'official', scan_scope: 'official', scan_scope_label: '官方標的範圍',
  market: { instruments: 1900, bars: 1900, groups: 40, source: 'twse', source_label: 'TWSE／TPEx 官方資料' },
  data_quality: { latest_run: 'success', latest_run_source: 'twse', latest_run_date: '2026-10-22', latest_run_records: 1900, data_as_of: '2026-10-22', error: null, updated_at: null },
  market_overview: overviewWithIndexes(),
}
const client = new QueryClient()
client.setQueryData(['home-summary'], summary)
// The stock page's query key: /stocks/TWSE/TAIEX and /market share one cache entry.
client.setQueryData(['stock-bars', 'TWSE', 'TAIEX', 'day'], fullBars)
client.setQueryData(['stock-bars', 'TPEx', 'TPEX', 'day'], tpexBars)
client.setQueryData(['stock-bars', 'TAIFEX', 'TX', 'day'], txBars)
const page = render('/market', <MarketPage />, client)
const pageText = text(page)
check(JSON.stringify(INDEX_SPECS.map((item) => `${item.exchange}/${item.symbol}`)) === '["TWSE/TAIEX","TPEx/TPEX","TAIFEX/TX"]', 'Issue 633: the three Taiwan rows read the bars API of TAIEX, TPEX and TX; no US rows')
const order = ['id="market-overview-title"', 'id="market-indexes-title"', 'id="market-chart-title"'].map((id) => page.indexOf(id))
check(order.every((at, i) => at > 0 && (i === 0 || at > order[i - 1])), `DESIGN_SYSTEM §4: 大盤概況 → 指數總表 → K 線, got ${order}`)
check(count(page, 'class="card-title"') === 1 && page.includes('>加權指數日線</h3>'), 'one shared chart, 加權指數 by default (Issue 564 replaces the three charts)')
check(!page.includes('market-us-title') && !page.includes('market-us-chart') && !page.includes('id="market-tpex-chart-title"'), 'no separate US panel or folded US charts, no second chart card')
check(!/大盤狀態/.test(pageText), 'no placeholder for 大盤狀態 (Issue 546) yet')
// Issue 732 (4-8, N-4 to N-6): the title is the h1 alone (no 說明 fold), and no lead, row hint or method note is on the page.
const pageTitle = slice(page, '<section class="page-title news-page-title">', '</section>')
check(pageTitle === '<section class="page-title news-page-title"><h1>大盤</h1>', `大盤頁首: the h1 only, got ${pageTitle}`)
check(!removedCopyIn(page).length, `大盤: removed copy is back: ${removedCopyIn(page).join('、')}`)
const overviewPanel = slice(page, 'id="market-overview-title"', 'id="market-indexes-title"')
for (const value of ['大盤概況', '資料 2026/10/22', '加權指數', '46,041.43', '-846.34（-1.81%）', '櫃買指數', '381.69', '-13.73（-3.47%）', '上市 9,334.37 集中市場總計', '上櫃 2,255.45 上櫃股票', '上市 上漲 247 · 下跌 756 · 平盤 74（3／5）', '上櫃 上漲 146 · 下跌 659 · 平盤 63（17／11）']) {
  check(text(overviewPanel).includes(value), `大盤概況: shows 「${value}」`)
}
check(count(overviewPanel, 'market-widget-dual') === 2 && !overviewPanel.includes('market-overview-more'), '大盤概況: four widgets, nothing folded on phones (the page is for the market)')
check(/class="market-widget-change[^"]*tone-down"/.test(overviewPanel), '大盤概況: a falling index change is green')
const explanation = text(slice(overviewPanel, '<details class="data-explanation"', '</details>'))
// N-4: the sources without internal codes (the API label since Issue 732); N-6: no note on how the TPEx change is computed.
for (const line of ['來源：上市為臺灣證券交易所；上櫃為證券櫃檯買賣中心', '成交金額範圍：上市為集中市場總計（含 ETF、權證等）；上櫃為上櫃股票', '紅色為上漲、綠色為下跌（台股慣例）']) {
  check(explanation.includes(line), `大盤概況 資料說明: 「${line}」, got ${explanation}`)
}
check(!explanation.includes('MI_INDEX') && !explanation.includes('tpex_mainborad_highlight') && !explanation.includes('收市指數'), `大盤概況 資料說明: no source codes or method, got ${explanation}`)

// ---- 指數總表 (AC-1; Issue 633: three Taiwan rows, no groups), each state of the fixture ----
const table = slice(page, 'id="market-indexes-title"', 'id="market-chart-title"')
const tableText = text(table)
check(count(table, 'class="market-index-row') === 3 && count(table, 'class="table-group-row"') === 0, `指數總表: three rows, no group titles, got ${count(table, 'class="market-index-row')} / ${count(table, 'class="table-group-row"')}`)
check(!/美股|S&amp;P|NASDAQ|道瓊|費城|FinMind/.test(table), `Issue 633: nothing about the US indexes in the table: ${tableText.slice(0, 300)}`)
for (const header of ['指數', '收盤（點）', '漲跌', '漲跌幅', '相對季線（MA60）', '來源']) check(table.includes(`>${header}</th>`), `指數總表: the 「${header}」 column`)
// #661 (decision 6835320079 D-c): no 資料日 column; a row's day is a 資料 line under its name.
check(!table.includes('>資料日</th>') && !table.includes('market-index-date'), '指數總表: no 資料日 column')
check(count(table, 'class="market-index-asof"') === 3, `指數總表: without a known page date every row states its day, got ${count(table, 'market-index-asof')}`)
const tableOn = (day: string, rows = indexRows()) => render('/market page date', <PageDateContext.Provider value={day}><IndexTablePanel overview={overviewWithIndexes(rows)} selected="taiex" onSelect={() => {}} /></PageDateContext.Provider>)
const rowIn = (markup: string, key: string) => text(slice(markup, `data-index="${key}"`, '</tr>')).trim()
const sameDayTable = tableOn('2026-10-22')
check(!rowIn(sameDayTable, 'taiex').includes('資料 ') && !rowIn(sameDayTable, 'tx').includes('資料 '), `page date 2026/10/22: rows of that day say no date: ${rowIn(sameDayTable, 'taiex')}`)
check(rowIn(sameDayTable, 'tpex').includes('資料 2026/10/21 非最新') && count(sameDayTable, 'market-index-stale') === 1, `page date 2026/10/22: TPEX of 10/21 keeps 「資料 2026/10/21 非最新」: ${rowIn(sameDayTable, 'tpex')}`)
// TX is often a day behind (the TAIFEX report may not have turned over by 21:30): the 「different, so stated」 case.
const lateTx = indexRows().map((row) => row.key === 'tx' ? { ...row, trading_date: '2026-10-21', freshness: 'stale' } : row)
check(rowIn(tableOn('2026-10-22', lateTx), 'tx').includes('資料 2026/10/21 非最新'), `TX a day late: 「資料 2026/10/21 非最新」 under its name: ${rowIn(tableOn('2026-10-22', lateTx), 'tx')}`)
const noData = indexRows().map((row): IndexRow => row.key === 'tx' ? { ...row, status: 'unavailable', trading_date: undefined, reason: 'fetch_failed', last_attempt_date: '2026-10-22' } : row)
check(rowIn(tableOn('2026-10-22', noData), 'tx').includes('無資料：最近一次擷取失敗（2026/10/22）'), 'a row without data still says why, page date or not')
// S-a: the 來源 sentence once; #666 moved it from under the table into the table's 資料說明 (390 has no 來源 column).
check(count(text(tableOn('2026-10-22')), INDEX_SOURCE_NOTE) === 1, '指數總表: the 來源 sentence once')
check(text(slice(table, '<details class="data-explanation"', '</details>')).includes(INDEX_SOURCE_NOTE) && !text(slice(table, '</table>', 'id="market-chart-title"')).includes(INDEX_SOURCE_NOTE) && !/<details class="data-explanation" open/.test(table), '指數總表: the 來源 sentence is in the closed 資料說明, not under the table')
check(indexTableNotes()[0] === INDEX_SOURCE_NOTE, '指數總表 資料說明: the 來源 sentence first')
check(/<th class="num">收盤（點）<\/th><th class="num">漲跌<\/th><th class="num">漲跌幅<\/th>/.test(table), '指數總表: close and change columns are numeric (right, mono)')
const rowOf = (key: string) => slice(table, `data-index="${key}"`, '</tr>')
const rowText = (key: string) => text(rowOf(key)).trim()
const expectRow = (key: string, parts: string[]) => { for (const part of parts) check(rowText(key).includes(part), `${key} row: 「${part}」, got ${rowText(key)}`) }
expectRow('taiex', ['加權指數', '46,041.43', '-846.34', '-1.81%', '2026/10/22', '之上', '季線 44,012.50', '臺灣證券交易所'])
check(!rowText('taiex').includes('非最新'), 'taiex: the latest data has no 非最新')
expectRow('tpex', ['櫃買指數', '395.42', '+2.10', '+0.53%', '2026/10/21 非最新', '資料不足（42／60 日）', '證券櫃檯買賣中心'])
expectRow('tx', ['台指期近月', '合約 2026/11', '46,110', '換月', '2026/10/22', '之下', '季線 46,502', '臺灣期貨交易所'])
check(!/46,110\.\d/.test(rowText('tx')) && !/46,502\.\d/.test(rowText('tx')), 'tx: whole points for the close and MA60 (DESIGN_SYSTEM §3)')
check(count(rowOf('tx'), '換月') === 2 && !/tone-(up|down)/.test(rowOf('tx')), 'tx on a roll day: 換月 in both change cells (the reason, not a blank; decision 6725073156), no up/down color')
check(tableText.includes('台指期近月 2026/10/22 換月（2026/10 → 2026/11），與前一筆是不同合約，不計漲跌'), `tx roll note under the table: ${tableText.slice(-400)}`)
check(count(table, 'market-index-stale') === 1, `非最新 in the warning color on TPEX, got ${count(table, 'market-index-stale')}`)
check(/data-index="taiex"(?:(?!<\/tr>)[\s\S])*tone-down/.test(table) && /data-index="tpex"(?:(?!<\/tr>)[\s\S])*tone-up/.test(table), '漲跌: 台股 colors on the change only, a fall green and a rise red')
check(!/market-index-ma60[^>]*>(?:(?!<\/td>)[\s\S])*tone-(up|down)/.test(table), '相對季線: no up/down colors (background, not a signal)')
check(tableText.includes('來源：加權指數 臺灣證券交易所；櫃買指數 證券櫃檯買賣中心；台指期近月 臺灣期貨交易所') && !tableText.includes('FinMind'), 'the 來源 note under the table (the column is hidden on phones)')
check(page.indexOf('data-index="taiex"') < page.indexOf('data-index="tpex"') && page.indexOf('data-index="tpex"') < page.indexOf('data-index="tx"') && !page.includes('data-index="spx"'), 'rows in table order')
const tableNotes = text(slice(table, '<details class="data-explanation"', '</details>'))
for (const line of [TAIFEX_ATTRIBUTION, '「非最新」：資料日不是台股資料日', '紅色為上漲、綠色為下跌（台股慣例）']) {
  check(tableNotes.includes(line), `指數總表 資料說明: 「${line}」, got ${tableNotes}`)
}
// N-5, N-6: no change or MA60 method in the table's 資料說明.
check(!removedCopyIn(table).length && !tableNotes.includes('漲跌：') && !tableNotes.includes('季線：'), `指數總表 資料說明: no method notes, got ${tableNotes}`)

// ---- selection (AC-2): the selected row, the URL, a click and Enter ----
check(/data-index="taiex"[^>]*aria-current="true"/.test(page) || /aria-current="true"[^>]*data-index="taiex"/.test(page), 'default: 加權指數 is the selected row')
check(count(table, 'is-selected') === 1 && count(table, 'aria-pressed="true"') === 1 && count(table, 'aria-pressed="false"') === 2, 'one selected row, its name button pressed')
for (const [location, key, title] of [['/market?index=tpex', 'tpex', '櫃買指數日線'], ['/market?index=tx', 'tx', '台指期近月日線'], ['/market?index=sox', 'taiex', '加權指數日線'], ['/market?index=nope', 'taiex', '加權指數日線'], ['/market?tab=x&index=tx', 'tx', '台指期近月日線']] as const) {
  const markup = render(location, <MarketPage />, client)
  const selectedRow = slice(markup, 'is-selected', '</tr>')
  check(markup.includes(`>${title}</h3>`) && count(markup, 'class="card-title"') === 1, `${location}: the chart is 「${title}」`)
  check(count(markup, 'is-selected') === 1 && markup.indexOf(`data-index="${key}"`) >= 0 && markup.lastIndexOf('<tr', markup.indexOf('is-selected')) === markup.lastIndexOf('<tr', markup.indexOf(`data-index="${key}"`)) && selectedRow.includes('aria-pressed="true"'), `${location}: the ${key} row is selected after a reload`)
}
const txPage = render('/market?index=tx', <MarketPage />, client)
check(text(txPage).includes('2026/10/10 合約 2026/10 · 未平倉 125,011 口 · 結算價 46,105') && text(txPage).includes(TAIFEX_ATTRIBUTION), 'the TX row: contract month, open interest and the attribution under the chart (Issue 552)')
check(selectedIndex(new URLSearchParams('index=tx')).key === 'tx' && selectedIndex(new URLSearchParams('index=dji')).key === 'taiex' && selectedIndex(new URLSearchParams('')).key === 'taiex' && selectedIndex(new URLSearchParams('index=TAIEX')).key === 'taiex', 'selectedIndex: ?index=<key>, 加權指數 otherwise (a US key too, Issue 633)')
check(indexSearch(new URLSearchParams('tab=x'), 'tx').toString() === 'tab=x&index=tx' && indexSearch(new URLSearchParams('index=tx&tab=x'), 'taiex').toString() === 'tab=x', 'indexSearch: sets ?index= and keeps other parameters; the default drops it')
// A click anywhere on a row calls onSelect with its key; the name is a native button whose click (Enter or Space on the
// focused button) bubbles to the row, so Tab reaches every row and Enter switches it.
const picked: string[] = []
const tree = hosts(IndexTableView({ overview: overviewWithIndexes(), selected: 'tx', onSelect: (key) => picked.push(key) }))
const rows = tree.filter((node) => node.type === 'tr' && typeof node.props['data-index'] === 'string')
check(rows.map((row) => row.props['data-index']).join() === 'taiex,tpex,tx', `rows: ${rows.map((row) => row.props['data-index']).join()}`)
for (const row of rows) (row.props.onClick as (() => void) | undefined)?.()
check(picked.join() === 'taiex,tpex,tx', `a click on each row selects it, got ${picked.join()}`)
const buttons = tree.filter((node) => node.type === 'button')
check(buttons.length === 3 && buttons.every((button) => button.props.type === 'button' && button.props.onClick === undefined && button.props.tabIndex === undefined && button.props.disabled === undefined), 'each row has one native button (focusable by Tab, Enter clicks it), no handler of its own to stop the click reaching the row')
check(buttons.map((button) => button.props['aria-pressed']).join() === 'false,false,true' && buttons.every((button) => button.props['aria-controls'] === 'market-index-chart'), 'aria-pressed on the selected row, every button controls the chart')
check(rows.find((row) => row.props['data-index'] === 'tx')?.props.className === 'market-index-row is-selected', 'the selected row has its class')
check(page.includes('id="market-index-chart"'), 'the chart has the id the buttons control')

// ---- AC-3: the MA60 shown is the row's indicators/v1 ma60; TAIEX is the 季線 strip's (#561) ----
const taiexRow = indexRows()[0]
const strip = { ...(summary.market_overview as MarketOverview), taiex_ma60: { trading_date: '2026-10-22', required_closes: 60, status: 'available', close: 46041.43, ma60: 44012.5, above: true, position: 'above', close_count: 250, segments: [], segment_window: { start: '2025-10-28', end: '2026-10-22', sessions: 250, max_segments: 3 } } as TaiexMa60 }
const withStrip = render('/market strip', <><MarketOverviewPanel overview={strip} /><IndexTablePanel overview={strip} selected="taiex" onSelect={() => {}} /></>)
check(text(slice(withStrip, 'class="market-ma60"', '</section>')).includes('在季線之上 （季線 44,012.50）') && text(slice(withStrip, 'data-index="taiex"', '</tr>')).includes('之上 季線 44,012.50'), 'TAIEX: the table and the 季線 strip show the same position and MA60')
const cell = indexMa60Cell(taiexRow, 2)
check(cell.kind === 'position' && cell.ma60 === '季線 44,012.50' && cell.position === '之上', `indexMa60Cell: the stored ma60 as is, got ${JSON.stringify(cell)}`)
check(JSON.stringify(indexMa60Cell({ ...taiexRow, ma60: { ...taiexRow.ma60!, ma60: 44012.004 } }, 2)) === JSON.stringify({ kind: 'position', position: '之上', ma60: '季線 44,012.00' }), 'indexMa60Cell: two decimals of the stored value, no recomputation')
for (const [reason, expected] of [['not_collected', '無資料：日線未收集'], ['row_date_mismatch', '無資料：日線最新為 2026/10/21'], ['ma60_unavailable', '無資料']] as const) {
  const item = indexMa60Cell({ ...taiexRow, ma60: { trading_date: '2026-10-22', required_closes: 60, status: 'unavailable', reason, latest_trading_date: '2026-10-21' } }, 2)
  check(item.kind === 'text' && item.text === expected, `indexMa60Cell(${reason}): 「${expected}」, got ${JSON.stringify(item)}`)
}

// ---- the shared chart: the stock page's StockBarsChart (coordinator decision 6715021190) ----
const chartPanel = page.slice(page.indexOf('id="market-chart-title"'))
check(page.includes('<h3 class="card-title" id="market-chart-title">加權指數日線</h3>') && page.includes('aria-labelledby="market-chart-title"'), '加權指數日線: the StockBarsChart card, titled for the index')
check(text(chartPanel).includes('資料 2026/10/22'), `加權指數日線: the last bar's date badge: ${text(chartPanel).slice(0, 160)}`)
check(chartPanel.includes('id="bars-interval-tab-day"') && chartPanel.includes('id="bars-interval-tab-week"') && text(chartPanel).includes('日K') && text(chartPanel).includes('週K'), '加權指數日線: the stock page period switch (日K／週K)')
check(chartPanel.includes('class="ma-toggles"') && chartPanel.includes('id="indicator-tab-macd"'), '加權指數日線: the stock page MA toggles and indicator panels')
check(text(chartPanel).includes('最近 40 根日線') && !text(chartPanel).includes('缺日不補'), '加權指數日線: the stock page chart meta, without the how-to-read clause (Issue 729)')
for (const header of ['開（點）', '收（點）', 'MA5（點）']) check(text(chartPanel).includes(header), `資料表: an index is in 點 (「${header}」)`)
check(!text(chartPanel).includes('收（元）') && text(chartPanel).includes('單位：指數與均線為點'), '資料表: no 元 for an index')
check(text(chartPanel).includes('2026/10/22 46,021.43 46,076.93 45,981.18 46,041.43'), '資料表: an index keeps two decimals and its real open, high and low')
check(text(chartPanel).includes('成交量（億股）') && text(chartPanel).includes('193.40') && text(chartPanel).includes('成交量為億股'), '資料表: an index volume is in 億股 (PR 553 review), 19,339,729,647 shares = 193.40')
check(text(chartPanel).includes('來源 臺灣證券交易所'), 'chart meta: the TAIEX report source is named')
const tpexChart = text(render('/market tpex', chart('tpex', tpexBars)))
check(tpexChart.includes('櫃買指數日線') && tpexChart.includes('來源 證券櫃檯買賣中心') && tpexChart.includes('10.70'), `櫃買指數日線: the same card on the TPEx index, volume in 億股: ${tpexChart.slice(0, 200)}`)
const txChart = text(render('/market tx', chart('tx', txBars)))
check(txChart.includes('台指期近月日線') && txChart.includes('來源 臺灣期貨交易所'), '台指期近月日線: the same card on the TX near month')
check(txChart.includes('成交量（口）') && txChart.includes('143,277') && txChart.includes('開（點）') && txChart.includes('46,110'), '台指期: whole points and volume in 口')
check(txChart.includes('2026/10/10 合約 2026/10 · 未平倉 125,011 口 · 結算價 46,105'), `台指期: the latest contract month, open interest and settlement: ${txChart.slice(-600)}`)
check(txChart.includes('自 2026/09/29 起收集，無更早歷史') && txChart.includes(TAIFEX_ATTRIBUTION), '台指期: when the history starts and the open-data attribution')
// Issue 732 (N-6): the TX footer keeps 只含一般交易時段 (the session scope); the roll rule and its price-gap note left.
check(txChart.includes('自 2026/09/29 起收集，無更早歷史；只含一般交易時段') && !removedCopyIn(txChart).length, `台指期: the session scope only: ${removedCopyIn(txChart).join('、')}`)
check(collectedSinceText(fullBars) === '自 2026/09/01 起收集，無更早歷史' && collectedSinceText({ ...fullBars, count: STOCK_BARS_LIMIT }) === null, 'collectedSinceText: only when the series is shorter than the request')
check(futuresLatestText(fullBars) === null, 'futuresLatestText: nothing for an index')
check(priceDigits(46041.43, 'index') === 2 && priceDigits(46041.43, 'stock') === 0, 'priceDigits: an index has two decimals, a stock above 500 none')
check(axisDigits(24500, 2) === 0 && axisDigits(8000, 2) === 0 && axisDigits(999, 2) === 2, 'price axis: index labels from 1,000 drop the decimals so 「8,000」 fits the phone gutter (Issue 547)')
check(INDEX_SPECS.map(chartTitle).join() === '加權指數日線,櫃買指數日線,台指期近月日線', 'chart titles: 「{名稱}日線」')
// The close-only TAIEX rows still read as before (synthetic bars, volume unit unverified).
const closeOnly = taiexBars([bar('2026-10-22', 46041.43, { open: 46041.43, high: 46041.43, low: 46041.43, volume: 0, source: 'twse_index' })])
const closeOnlyMarkup = text(render('/market close-only', chart('taiex', closeOnly)))
check(closeOnlyMarkup.includes('2026/10/22 46,041.43 46,041.43 46,041.43 46,041.43') && closeOnlyMarkup.includes('成交量（張）'), `close-only TAIEX rows: 開＝高＝低＝收, no unit change: ${closeOnlyMarkup.slice(-300)}`)
const fredChart = text(render('/market close-only chart', chart('taiex', fredBars)))
check(fredChart.includes(CLOSE_ONLY_NOTE), `a close-only series: the close-only note: ${fredChart.slice(0, 300)}`)
check(fredChart.includes('2026/10/22 46,041.43') && !fredChart.includes('2026/10/22 46,021.43'), 'close-only chart table: the close, no open/high/low')
const theme = readChartTheme(() => 'black')
const layout = chartLayout(320)
const fredOption = buildBarsChartOption(fredBars, { panel: 'macd', panelState: { kind: 'chart' } as never, visibleMa: new Set(), theme, layout, zoom: { start: 0, end: 100 }, digits: 2 })
const closeLine = (fredOption.series as Array<{ name?: string; xAxisIndex?: number; data?: unknown[] }>).find((series) => series.name === '收盤' && series.xAxisIndex === 0)
check(closeLine?.data?.length === fredRows.length && closeLine.data[fredRows.length - 1] === 46041.43, 'close-only chart: one close line on the price pane')
const taiexOption = buildBarsChartOption(fullBars, { panel: 'macd', panelState: { kind: 'chart' } as never, visibleMa: new Set(), theme, layout, zoom: { start: 0, end: 100 }, digits: 2 })
check(!(taiexOption.series as Array<{ name?: string; xAxisIndex?: number }>).some((series) => series.name === '收盤' && series.xAxisIndex === 0), 'a series with candles has no extra close line')
check(isCloseOnlySeries(fredRows) && !isCloseOnlySeries(days) && !isCloseOnlySeries([]), 'isCloseOnlySeries: every bar close-only')
// DESIGN_SYSTEM §6: only a whole close-only series gets the line. A Taiwan index with one day lacking open/high/low
// (Issue 552) keeps its candles, no close line and no note, as before.
const mixedRows = days.map((row, i) => i === 10 ? { ...row, open: null, high: null, low: null, price_reason: 'source_missing_ohlc' } : row)
const mixedOption = buildBarsChartOption(taiexBars(mixedRows), { panel: 'macd', panelState: { kind: 'chart' } as never, visibleMa: new Set(), theme, layout, zoom: { start: 0, end: 100 }, digits: 2 })
check(!(mixedOption.series as Array<{ name?: string; xAxisIndex?: number }>).some((series) => series.name === '收盤' && series.xAxisIndex === 0), 'a Taiwan index with one close-only day: no close line')
const mixedChart = text(render('/market mixed', chart('taiex', taiexBars(mixedRows))))
check(!mixedChart.includes(CLOSE_ONLY_NOTE) && mixedChart.includes('來源 臺灣證券交易所'), 'a Taiwan index with one close-only day: no close-only note')

// ---- no data: no bars, a failed bars request, a loading request, no overview, no indexes ----
for (const item of INDEX_SPECS) {
  const emptyBars = render(`/market ${item.key}`, chart(item.key, taiexBars([])))
  check(text(emptyBars).includes(chartTitle(item)) && text(emptyBars).includes('無資料') && text(emptyBars).includes('來源未提供日線') && text(emptyBars).includes('資料日期未提供') && !emptyBars.includes('chart-data-table'), `沒有日線（${item.key}）: 無資料＋來源未提供日線, no table: ${text(emptyBars)}`)
  check(text(emptyBars).includes(TAIFEX_ATTRIBUTION) === (item.key === 'tx'), `沒有日線（${item.key}）: the TX attribution stays, only on its own chart`)
}
const failedBars = render('/market', chart('tpex', undefined, { interval: 'week', error: new Error('HTTP 502') }))
check(text(failedBars).includes('資料暫時無法載入') && text(failedBars).includes('HTTP 502'), `載入失敗: 資料暫時無法載入: ${text(failedBars)}`)
const loadingBars = render('/market', chart('tx', undefined, { loading: true }))
check(loadingBars.includes('aria-busy="true"'), 'loading: a skeleton')
for (const [name, overview] of [['只有上市', overviewTwseOnly()], ['都沒有', overviewNone()], ['欄位不存在', undefined]] as const) {
  const markup = text(render(`/market ${name}`, <MarketOverviewPanel overview={overview} />))
  check(markup.includes('上櫃大盤資料未取得'), `大盤概況（${name}）: 上櫃大盤資料未取得`)
  check(name === '只有上市' ? markup.includes('46,041.43') && !markup.includes('381.69') && !markup.includes('上櫃為') : markup.includes('上市大盤資料未取得') && !/\d,\d{3}\.\d{2}/.test(markup), `大盤概況（${name}）: the shown exchange as usual, no number for the missing one`)
}
// An API without market_overview.indexes (or before the first collect): three rows that say they have no data.
const noIndexes = render('/market no indexes', <IndexTablePanel overview={overviewBoth()} selected="taiex" onSelect={() => {}} />)
check(count(noIndexes, 'class="market-index-row') === 3 && count(noIndexes, '無資料：尚未收集') === 3 && !/\d,\d{3}\.\d{2}/.test(text(noIndexes)), `no indexes: three rows of 無資料：尚未收集, got ${count(noIndexes, '無資料：尚未收集')}`)
const noSession = render('/market no session', <IndexTablePanel overview={overviewWithIndexes(indexRows().map((row) => row.group === 'tw' ? { key: row.key, group: 'tw', exchange: row.exchange, symbol: row.symbol, name: row.name, instrument_type: row.instrument_type, status: 'unavailable', reason: 'no_verified_session', ma60: null, source: row.source } : row))} selected="taiex" onSelect={() => {}} />)
check(count(noSession, '無資料：尚無已驗證的資料日') === 3, 'Taiwan rows without a verified session say so')
const otherScope = { ...overviewBoth(), exchanges: overviewBoth().exchanges.map((row) => row.exchange === 'TPEx' ? { ...row, turnover: { value: 1e8, scope: 'tpex_all', scope_label: '上櫃全部證券' } } : row) }
check(text(render('MarketOverviewView other scope', <MarketOverviewView overview={otherScope} />)).includes('上櫃 1.00 上櫃全部證券'), '大盤概況: an unknown scope shows the API scope_label')
check(JSON.stringify(marketOverviewNotes(overviewNone())) === JSON.stringify(['紅色為上漲、綠色為下跌（台股慣例）']), `資料說明 without data: only the red/green line, got ${JSON.stringify(marketOverviewNotes(overviewNone()))}`)
check(!indexTableNotes().some((line) => line.startsWith('Copyright')), '資料說明 without US data: no copyright notice')

// ---- 加權指數與季線, Issue 561: above, below or equal, too few closes, and no data ----
const ma60 = (extra: Partial<TaiexMa60>): TaiexMa60 => ({
  trading_date: '2026-10-22', required_closes: 60, status: 'available', close: 46041.43, ma60: 44012.5, above: true, position: 'above', close_count: 250,
  segments: [
    { start: '2026-09-01', end: '2026-10-22', sessions: 37, ongoing: true, starts_before_window: false },
    { start: '2026-06-02', end: '2026-07-15', sessions: 31, ongoing: false, starts_before_window: false },
    { start: '2025-10-28', end: '2025-10-28', sessions: 1, ongoing: false, starts_before_window: true },
  ],
  segment_window: { start: '2025-10-28', end: '2026-10-22', sessions: 250, max_segments: 3 },
  source: { label: '臺灣證券交易所', bar_source: 'twse_index_ohlcv', formula_version: 'indicators/v1', computed_at: '2026-10-22T10:40:00+00:00', data_as_of: '2026-10-22' },
  ...extra,
})
const ma60Panel = (item: TaiexMa60 | undefined) => {
  const markup = render(`/market ma60 ${item?.status}`, <MarketOverviewPanel overview={{ ...overviewBoth(), taiex_ma60: item }} />)
  return { markup, strip: markup.slice(markup.indexOf('class="market-ma60"')), notes: marketOverviewNotes({ ...overviewBoth(), taiex_ma60: item }) }
}
const above = ma60Panel(ma60({}))
check(text(above.strip).includes('加權指數與季線（MA60） 點'), `季線: the strip's label and unit: ${text(above.strip).slice(0, 120)}`)
check(text(above.strip).includes('加權指數 46,041.43（2026/10/22） 在季線之上 （季線 44,012.50）'), `季線（之上）: close, date, position and MA60: ${text(above.strip).slice(0, 200)}`)
check(text(above.strip).includes('近 250 個交易日在季線之上：2026/09/01–2026/10/22（37 日，持續中）；2026/06/02–2026/07/15（31 日）；2025/10/28（或更早）（1 日）'), `季線: the newest runs first, an open start said: ${text(above.strip)}`)
check(above.markup.indexOf('class="market-ma60"') > above.markup.indexOf('market-overview-grid'), '季線: under the four widgets, in the 大盤概況 panel')
check(!/tone-(up|down)/.test(above.strip.slice(0, above.strip.indexOf('</section>'))), '季線: no up/down colors (background, not a signal)')
// Issue 732 (N-5, 4-8): no MA60 definition or background note in 資料說明, whatever the strip shows.
check(!above.notes.some((line) => line.startsWith('季線')) && !removedCopyIn(above.markup).length, `季線 資料說明: no method notes: ${JSON.stringify(above.notes)}`)
const below = ma60Panel(ma60({ close: 43000, ma60: 44012.5, above: false, position: 'below', segments: [{ start: '2026-09-01', end: '2026-10-21', sessions: 36, ongoing: false, starts_before_window: false }] }))
check(text(below.strip).includes('加權指數 43,000.00（2026/10/22） 在季線之下 （季線 44,012.50）') && !text(below.strip).includes('在季線之上 （'), `季線（之下）: ${text(below.strip).slice(0, 200)}`)
check(text(below.strip).includes('2026/09/01–2026/10/21（36 日）') && !text(below.strip).includes('持續中'), '季線（之下）: the last run has ended')
const equal = ma60Panel(ma60({ close: 44012.5, above: false, position: 'equal', segments: [] }))
check(text(equal.strip).includes('與季線持平 （季線 44,012.50）') && text(equal.strip).includes('近 250 個交易日沒有在季線之上的日子'), `季線（持平）: not above, no runs: ${text(equal.strip).slice(0, 200)}`)
const short = ma60Panel({ trading_date: '2026-10-22', required_closes: 60, status: 'insufficient', reason: 'insufficient_closes', close_count: 59 })
check(text(short.strip).includes('季線資料不足：加權指數到 2026/10/22 只有 59 個交易日收盤，季線需要 60 個'), `季線（資料不足）: the reason: ${text(short.strip).slice(0, 200)}`)
check(!/季線之[上下]|持平/.test(text(short.markup)), `季線（資料不足）: no position anywhere on the panel: ${text(short.markup)}`)
check(!short.notes.some((line) => line.startsWith('季線')), '季線（資料不足）: the strip says why; 資料說明 does not explain the 60 closes')
for (const [item, reason] of [
  [{ trading_date: null, required_closes: 60, status: 'unavailable', reason: 'no_verified_session' }, '季線無資料：尚無已驗證的資料日'],
  [{ trading_date: '2026-10-22', required_closes: 60, status: 'unavailable', reason: 'not_collected' }, '季線無資料：加權指數日線未收集'],
  [{ trading_date: '2026-10-22', required_closes: 60, status: 'unavailable', reason: 'row_date_mismatch', latest_trading_date: '2026-10-21' }, '季線無資料：加權指數日線最新為 2026/10/21，不是資料日'],
  [{ trading_date: '2026-10-22', required_closes: 60, status: 'unavailable', reason: 'indicator_not_computed' }, '季線無資料：季線尚未計算'],
  [{ trading_date: '2026-10-22', required_closes: 60, status: 'unavailable', reason: 'ma60_unavailable', null_reason: 'invalid_bar' }, '季線無資料：當日收盤無法計算季線'],
  [undefined, '季線無資料：尚未提供'],
] as const) {
  const panel = ma60Panel(item as TaiexMa60 | undefined)
  check(text(panel.strip).includes(reason) && !/季線之[上下]|持平/.test(text(panel.markup)), `季線（${item?.reason ?? '欄位不存在'}）: 「${reason}」, no position: ${text(panel.strip).slice(0, 160)}`)
  check(!panel.notes.some((line) => line.startsWith('季線')), `季線（${item?.reason ?? '欄位不存在'}）: no MA60 definition in 資料說明`)
}

// ---- pure helpers ----
const items = summaryItems(overviewTwseOnly())
check(items[0].close === '46,041.43' && items[0].pct === '-1.81%' && items[0].tone === 'tone-down' && items[1].close === null, `summary items: ${JSON.stringify(items)}`)
const small = summaryItems({ ...overviewBoth(), exchanges: overviewBoth().exchanges.map((row) => row.exchange === 'TWSE' ? { ...row, index: { ...row.index!, change_pct: -0.0049 } } : row) })
check(small[0].pct === '-0.49%' && small[0].tone === 'tone-down', `a small fall (-0.49%) is still green, got ${small[0].tone}`)

// ---- layout rules the static markup cannot show ----
const css = fs.readFileSync(path.join(__dirname, '..', 'styles.css'), 'utf8')
check(!css.includes('market-overview-more') && !css.includes('market-us-'), 'Issue 549/564: no folded overview and no US panel styles left')
check(/\.market-summary-item \{[^}]*white-space:\s*nowrap/.test(css), 'summary: an index item never breaks inside')
check(/\.market-index-row\.is-selected \{[^}]*var\(--color-primary-soft\)/.test(css) && /\.market-index-row\.is-selected td:first-child \{[^}]*inset 3px 0 0 var\(--color-primary\)/.test(css), '指數總表: the selected row has the selection background and a primary bar')
const phone = css.slice(css.indexOf('/* 指數總表 on phones'))
check(/\.market-index-table tr \{[^}]*display: grid;[^}]*grid-template-columns: minmax\(0, 1fr\) auto auto auto/.test(phone) && /\.market-index-table \.market-index-ma60 \{[^}]*grid-row: 2/.test(phone) && !css.includes('market-index-date'), '指數總表 on phones: each row two lines (the name with its 資料 line and the numbers, then MA60), no horizontal scroll')

// ---- Issue 1723 on a fake API: the page asks for /home/summary and the daily K bars, never /dashboard ----
// No DOM here: a server render registers the page's queries, each is then mounted with a QueryObserver (what a mounted
// useQuery subscribes) against a fake fetch, and the page is rendered again from the cache once the answered requests
// settled. A delayed answer never comes within the run; a failed one answers 500. The client is the app's
// (createQueryClient) with retryOnMount: false, so the second render shows what the mounted page shows after a failure.
type MarketAnswer = 'ok' | 'delay' | 'error'
const SUMMARY_URL = '/home/summary'
const TAIEX_BARS_URL = '/stocks/TWSE/TAIEX/bars?interval=day&limit=250'
const answerJson = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
function marketClient(): QueryClient {
  const client = createQueryClient()
  client.setDefaultOptions({ queries: { ...client.getDefaultOptions().queries, gcTime: Infinity, retryDelay: 5, retryOnMount: false } })
  return client
}
async function mountAll(client: QueryClient, element: ReactElement, location: string, answers: { summary: MarketAnswer; bars: MarketAnswer }) {
  // The queries this page uses: the ones its render builds or finds in the cache (another page's stay unmounted).
  const cache = client.getQueryCache()
  const build = cache.build.bind(cache)
  const used = new Set<Query>()
  cache.build = ((...args: Parameters<typeof build>) => { const query = build(...args); used.add(query as Query); return query }) as typeof cache.build
  try {
    renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element}</StaticRouter></QueryClientProvider>)
  } finally {
    cache.build = build
  }
  const requested: string[] = []
  const timers: Array<ReturnType<typeof setTimeout>> = []
  const realFetch = globalThis.fetch
  globalThis.fetch = ((input: RequestInfo | URL) => {
    const url = String(input)
    requested.push(url)
    const answer = url.includes(SUMMARY_URL) ? answers.summary : url.includes(TAIEX_BARS_URL) ? answers.bars : null
    const body = url.includes(SUMMARY_URL) ? summary : url.includes('/dashboard') ? summary : url.includes(TAIEX_BARS_URL) ? fullBars : null
    if (answer === 'error') return Promise.resolve(answerJson({ detail: 'boom' }, 500))
    if (answer === 'delay') return new Promise<Response>((resolve) => {
      const timer = setTimeout(() => resolve(answerJson(body)), 40_000)
      ;(timer as unknown as { unref?: () => void }).unref?.()
      timers.push(timer)
    })
    return Promise.resolve(body ? answerJson(body) : answerJson({ detail: 'not in the fake API' }, 404))
  }) as typeof fetch
  const delayed = (query: Query) => (String(query.queryKey[0]) === 'home-summary' && answers.summary === 'delay') || (String(query.queryKey[0]) === 'stock-bars' && answers.bars === 'delay')
  const leave: Array<() => void> = []
  try {
    for (const query of used) {
      if ((query.options as { enabled?: unknown }).enabled === false) continue
      leave.push(new QueryObserver(client, { queryKey: query.queryKey, queryFn: query.options.queryFn, retry: query.options.retry }).subscribe(() => undefined))
    }
    const started = Date.now()
    while (Date.now() - started < 2000) {
      await new Promise((resolve) => setTimeout(resolve, 5))
      if ([...used].every((query) => delayed(query) || query.state.fetchStatus === 'idle')) break
    }
    const markup = renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element}</StaticRouter></QueryClientProvider>)
    return { markup, requested }
  } finally {
    leave.forEach((stop) => stop())
    globalThis.fetch = realFetch
    timers.forEach(clearTimeout)
  }
}
const overviewPart = (markup: string) => slice(markup, '</h1>', 'id="market-chart-title"')
const chartPart = (markup: string) => markup.slice(Math.max(0, markup.indexOf('id="market-chart-title"')))
const chartReads = (markup: string) => chartPart(markup).includes('class="chart-stage"') && text(chartPart(markup)).includes('2026/10/22 46,021.43 46,076.93 45,981.18 46,041.43') && !chartPart(markup).includes('aria-busy="true"')
const TodayPageView = AppModule.TodayPage as () => ReactElement
// Driven (and awaited) by scripts/ci-test.cjs: it swaps fetch, so no other suite may run meanwhile.
export async function runMarketLoadingChecks(): Promise<number> {
  let count = 0
  const errors: string[] = []
  const expect = (condition: boolean, message: string) => { count++; if (!condition) errors.push(message) }
  const asked = (requested: string[]) => JSON.stringify(requested.map((url) => url.replace(/^.*\/api/, '')))
  // AC-1: a fresh visit asks for the summary and the chart only; with the same fixture the page is the cached page above.
  {
    const client = marketClient()
    const { markup, requested } = await mountAll(client, <MarketPage />, '/market', { summary: 'ok', bars: 'ok' })
    expect(!requested.some((url) => url.includes('/dashboard')), `大盤頁不請求 /dashboard: ${asked(requested)}`)
    expect(requested.length === 2 && requested.some((url) => url.endsWith(SUMMARY_URL)) && requested.some((url) => url.endsWith(TAIEX_BARS_URL)), `大盤頁只請求 /home/summary 與加權指數日 K: ${asked(requested)}`)
    expect(markup === page, `大盤頁: the fetched page is the page drawn from the same fixture: ${text(markup).slice(0, 300)}`)
    client.clear()
  }
  // AC-1: from the home page the summary is in the cache already; the market page asks for the chart alone.
  {
    const client = marketClient()
    const home = await mountAll(client, <TodayPageView />, '/', { summary: 'ok', bars: 'ok' })
    expect(home.requested.filter((url) => url.endsWith(SUMMARY_URL)).length === 1, `首頁 asks for /home/summary once: ${asked(home.requested)}`)
    const { markup, requested } = await mountAll(client, <MarketPage />, '/market', { summary: 'ok', bars: 'ok' })
    expect(!requested.some((url) => url.includes(SUMMARY_URL) || url.includes('/dashboard')), `先開首頁再進大盤: 不再請求 /home/summary（也不請求 /dashboard）: ${asked(requested)}`)
    expect(requested.length === 1 && requested[0].endsWith(TAIEX_BARS_URL), `先開首頁再進大盤: only the daily K bars go out: ${asked(requested)}`)
    expect(overviewPart(markup) === overviewPart(page) && chartReads(markup), `先開首頁再進大盤: 概況與指數總表 from the home page's summary: ${text(overviewPart(markup)).slice(0, 200)}`)
    client.clear()
  }
  // AC-2: the summary slow or failing leaves the overview's loading and failure copy; the chart reads anyway. The chart
  // failing leaves the overview as it is.
  for (const [label, answers] of [
    ['/home/summary 延遲 40 秒', { summary: 'delay', bars: 'ok' }],
    ['/home/summary 回 500', { summary: 'error', bars: 'ok' }],
    ['日 K 回 500', { summary: 'ok', bars: 'error' }],
  ] as const) {
    const client = marketClient()
    const { markup } = await mountAll(client, <MarketPage />, '/market', answers)
    const overview = overviewPart(markup)
    if (answers.summary === 'delay') expect(overview.includes('aria-busy="true"') && overview.includes('大盤概況載入中…') && !overview.includes('id="market-overview-title"'), `${label}: 概況顯示載入中: ${text(overview)}`)
    if (answers.summary === 'error') expect(text(overview).includes('資料暫時無法載入') && text(overview).includes('API 500') && !overview.includes('id="market-overview-title"'), `${label}: 概況顯示「資料暫時無法載入」: ${text(overview)}`)
    if (answers.summary === 'ok') expect(overview === overviewPart(page), `${label}: 概況與指數總表照常顯示: ${text(overview).slice(0, 200)}`)
    if (answers.bars === 'ok') expect(chartReads(markup), `${label}: 日 K 照常顯示: ${text(chartPart(markup)).slice(0, 200)}`)
    else expect(text(chartPart(markup)).includes('資料暫時無法載入'), `${label}: 日 K 顯示「資料暫時無法載入」: ${text(chartPart(markup)).slice(0, 200)}`)
    client.clear()
  }
  if (errors.length) throw new Error(`${errors.length} of ${count} market loading checks failed:\n- ${errors.join('\n- ')}`)
  return count
}

void routeChecks.then(() => {
  if (failures.length) throw new Error(`${failures.length} of ${checks} market checks failed:\n- ${failures.join('\n- ')}`)
})
