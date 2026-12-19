import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import * as AppModule from '../App'
import type { ActionNearness, ActionNearnessItem, ActionSummary, ActionTierSummary, ActionsResponse, HomeHoldings, HomeSummary, Position } from '../types'
import { action } from '../today/today.fixtures'
import { parseStockTab, stockTabSearch } from '../stock/stockTabs'
import { PageDateContext } from '../components/pageDate'
import { ActionFilters, ActionTierList, ActionTierSectionView } from './ActionViews'
import { ACTION_TIER_PREVIEW, actionClose, CONDITIONS_PENDING_TEXT, EMPTY_TEXT, LEVELS_NOTE, NEAR_RESEARCH_LINK, SEARCH_NOTE, hiddenSentence, nearCopy, previewTiers, tierSections } from './actionTiers'
import { removedCopyIn } from '../removedCopy.fixtures'

// Action centre tiers (#278, UI_COPY_SPEC §5, DESIGN_SYSTEM §5 行動列表／篩選膠囊／庫存一行), the tier 3 接近成立 cards
// and the tier 2／4 lines (#277-B, UI_COPY_SPEC §6, DESIGN_SYSTEM §7), and the today page's holding line reading every
// holding (#297 review L1). Every check runs and the failures are listed together.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
type Props = Record<string, unknown>
const appComponent = (name: string) =>
  ((AppModule as Record<string, unknown>)[name] ?? (() => { throw new Error(`App does not export ${name}`) })) as (props: Props) => ReactElement | null
const render = (name: string, element: () => ReactElement, cache: Array<[unknown[], unknown]> = [], location = '/'): string => {
  try {
    const client = new QueryClient()
    for (const [key, value] of cache) client.setQueryData(key, value)
    return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element()}</StaticRouter></QueryClientProvider>)
  } catch (error) {
    checks++
    failures.push(`${name}: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
    return ''
  }
}
const text = (markup: string) => markup.replace(/<[^>]+>/g, '')
const count = (markup: string, needle: string) => markup.split(needle).length - 1

const row = (symbol: string, tier: 0 | 1 | 2 | 3 | 4 | 5, state: string, extra: Partial<ActionSummary> = {}) =>
  action(symbol, `名稱${symbol}`, state, { tier, data_cutoff: '2026-10-22', current_price: 21.1, price_change: 0.5, price_change_pct: 0.0243, ...extra })

function summary(extra: Partial<ActionTierSummary> = {}): ActionTierSummary {
  return {
    total: 4, held: 0, held_unknown: 0, scope: 'filtered_results', tier_version: 'action_tier_v1', view: 'focus', include_etf: false,
    tiers: [
      { tier: 0, key: 'holding_risk', label: '持倉風險', stock: 0, etf: 0, shown: 0 },
      { tier: 1, key: 'candidate', label: '今日候選', stock: 2, etf: 0, shown: 2 },
      { tier: 2, key: 'conditional', label: '其他成立條件', stock: 50, etf: 8, shown: 50 },
      { tier: 3, key: 'near', label: '接近成立', stock: 0, etf: 0, shown: 0 },
      { tier: 4, key: 'observation', label: '其他觀察', stock: 1310, etf: 140, shown: 2 },
      { tier: 5, key: 'data_insufficient', label: '資料不足', stock: 129, etf: 8, shown: 0 },
    ],
    hidden: { etf: 186, observation: 1308, data_insufficient: 129 },
    views: { focus: 54, with_observation: 1362, all: 1491 },
    etf: 8,
    ...extra,
  }
}

const candidate = (symbol: string, rank: number) => row(symbol, 1, 'conditional_entry', {
  candidate: { rank, total_score: 80 - rank }, trigger_price: 21.5, invalid_price: 20.1, target_1: 23.8, trigger_kind: 'breakout',
})
const page = (items: ActionSummary[], extra: Partial<ActionTierSummary> = {}): ActionsResponse => ({
  items,
  meta: { limit: 20, next_cursor: null, has_more: false, sort: 'action_tier_v1', data_as_of: '2026-10-22', total: items.length },
  summary: summary(extra),
})
const firstPage = () => page([candidate('1712', 1), candidate('6416', 2), row('2010', 2, 'conditional_entry', { trigger_price: 30, invalid_price: 28, target_1: 33 }), row('1234', 4, 'no_condition', { watchlisted: true, primary_reason: { label: '突破條件差 3 項', scope: 'x' } })])

// ---- counts and the hidden line come from summary (UI_COPY_SPEC §5) ----
const filters = render('ActionFilters', () => <ActionFilters summary={summary()} view="focus" includeEtf={false} searching={false} onViewChange={() => {}} onIncludeEtfChange={() => {}} />)
// Issue 649: only the selected chip carries its count; the other chips and 含 ETF are names.
const chipTexts = [...filters.matchAll(/<button [^>]*>([^<]*)<\/button>/g)].map((match) => match[1])
check(JSON.stringify(chipTexts) === JSON.stringify(['重點 54', '含其他觀察', '全部']), `篩選膠囊: the selected chip's count from summary, the others names only, got ${JSON.stringify(chipTexts)}`)
check(text(filters).includes('含 ETF') && !text(filters).includes('含 ETF（') && !text(filters).includes('1,362') && !text(filters).includes('1,491'), `篩選膠囊: no count on 含 ETF or the other chips, got ${text(filters)}`)
const allView = render('ActionFilters all', () => <ActionFilters summary={summary({ view: 'all' })} view="all" includeEtf={false} searching={false} onViewChange={() => {}} onIncludeEtfChange={() => {}} />)
check(/aria-pressed="true"[^>]*>全部 1,491</.test(allView) && text(allView).includes('重點') && !text(allView).includes('重點 54'), `篩選膠囊: the count follows the selected chip, got ${text(allView)}`)
check(count(filters, 'aria-pressed="true"') === 1 && /aria-pressed="true"[^>]*>重點 54/.test(filters), '篩選膠囊: only 重點 is selected by default')
check(filters.includes('filter-chip-selected') && count(filters, 'class="badge filter-chip') === 3, '篩選膠囊: three badge chips, the selected variant on one')
// Issue 649: the counts stay on the chip row; Issue 732 (4-9): no note on why rows are hidden, anywhere.
const sentence = '預設隱藏：ETF 186 檔、其他觀察 1,308 檔、資料不足 129 檔'
check(filters.includes(`<span class="small-note action-hidden-note">${sentence}</span>`) && !removedCopyIn(filters).length, `預設隱藏句: the counts from summary.hidden, without the note, got ${text(filters)}`)
check(/^<div class="action-filters"><div class="filter-chips"[^]*<\/div><label class="check-label">[^]*<\/label><span class="small-note action-hidden-note">[^<]*<\/span><\/div>$/.test(filters), `篩選列: chips, 含 ETF and the hidden counts in one row, got ${filters}`)
check(hiddenSentence(summary({ hidden: { etf: 0, observation: 3, data_insufficient: 0 }, view: 'all' })) === '目前隱藏：其他觀察 3 檔', '隱藏句: a zero part is left out and a non-default filter says 目前隱藏')
check(hiddenSentence(summary({ hidden: { etf: 0, observation: 0, data_insufficient: 0 }, view: 'all', include_etf: true })) === null, '隱藏句: nothing hidden, no line')
const searching = render('ActionFilters search', () => <ActionFilters summary={summary()} view="focus" includeEtf={false} searching onViewChange={() => {}} onIncludeEtfChange={() => {}} />)
check(text(searching).includes(SEARCH_NOTE) && !text(searching).includes('預設隱藏'), '搜尋: the line says the search ignores the filters')

// ---- one section per tier with rows; 顯示 k／N 檔 and 顯示更多 page the tier ----
const sections = tierSections(firstPage())
check(sections.map((section) => `${section.tier}:${section.items.length}/${section.shown}`).join(' ') === '1:2/2 2:1/50 4:1/2', `區塊: tiers with shown rows only, got ${sections.map((section) => `${section.tier}:${section.items.length}/${section.shown}`).join(' ')}`)
const more = tierSections(firstPage(), { 2: [page([row('2010', 2, 'conditional_entry'), row('2038', 2, 'conditional_entry')])] })
check(more[1].items.map((item) => item.instrument.symbol).join(',') === '2010,2038', '顯示更多: a tier page appends its rows after the first page, without repeating one')
const list = render('ActionTierList', () => <ActionTierList sections={sections} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />)
for (const line of ['今日候選', '顯示 2／2 檔', '其他成立條件', '顯示 1／50 檔', '顯示更多（還有 49 檔）', '其他觀察', '顯示 1／2 檔', '顯示更多（還有 1 檔）']) check(text(list).includes(line), `區塊: shows 「${line}」`)
check(count(list, '顯示更多') === 2, '顯示更多: only where the tier has rows not loaded')
// #463 (UI_COPY_SPEC §5, §8.4): the level headers name 元 and the single target is 目標一; phone cards label the same.
const firstTable = list.slice(list.indexOf('<table'), list.indexOf('</table>'))
const actionHeaders = [...firstTable.matchAll(/<th[^>]*>([\s\S]*?)<\/th>/g)].map((match) => match[1].replace(/<[^>]+>/g, ''))
for (const header of ['最近收盤（元）', '進場區（元）', '停損（元）', '目標一（元）', '總分（0–100）']) check(actionHeaders.includes(header), `行動列表表頭: 「${header}」, got ${actionHeaders.join('|')}`)
check(!actionHeaders.includes('目標'), '行動列表表頭: no bare 「目標」')
check(/<dt>目標一（元）<\/dt>/.test(list) && !/<dt>目標<\/dt>/.test(list), '行動卡片: the target is labelled 目標一（元）')
check(count(list, 'data-action-row=') === 4 && count(list, 'data-action-card=') === 4, '區塊: one table row and one phone card per loaded row')
check(/<td><span class="candidate-rank"[^>]*>#1<\/span><\/td>/.test(list), '今日候選: the first cell is the rank')
check(count(list, 'href="/stocks/TWSE/1712?tab=research"') >= 2, '每列: links to the stock research tab')
// #661 (decision 6835320079 D-c): no 資料日 column; without a known page date every row still states its day under the name.
check(!actionHeaders.includes('資料日'), '行動列表表頭: no 資料日 column')
check(count(list, '<div class="small-note action-row-date">資料 2026/10/22</div>') === 4, `每列: without a page date, 「資料 2026/10/22」 under each name, got ${count(list, 'action-row-date')}`)
const onPage = (day: string) => render(`ActionTierList page ${day}`, () => <PageDateContext.Provider value={day}><ActionTierList sections={sections} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} /></PageDateContext.Provider>)
const samePage = onPage('2026-10-22')
check(!samePage.includes('action-row-date') && !samePage.includes('action-card-date') && !text(samePage).includes('資料 2026/10/22'), '每列: a row of the page date says no date (the navbar has it)')
const laterPage = onPage('2026-10-23')
check(count(laterPage, '<div class="small-note action-row-date">資料 2026/10/22</div>') === 4 && count(laterPage, 'action-card-date') === 4, '每列: a row of another day than the page still says 「資料 2026/10/22」 (table and card)')
// U-a: 「單位：…元」 once, above the first levels table with rows (tier 1 here: this list has no tier 0).
check(count(list, LEVELS_NOTE) === 1 && list.indexOf(LEVELS_NOTE) < list.indexOf('data-tier="2"'), `單位: one units line, on the first drawn levels table, got ${count(list, LEVELS_NOTE)}`)
const noFirst = render('ActionTierList without tier 1 rows', () => <ActionTierList sections={sections.filter((section) => section.tier !== 1)} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />)
check(count(noFirst, LEVELS_NOTE) === 1 && noFirst.indexOf(LEVELS_NOTE) > noFirst.indexOf('data-tier="2"'), '單位: with no tier 1 table the line moves to the next drawn levels table')
check(text(list).includes('突破條件差 3 項'), '其他觀察: the 說明 column has the main reason')
check(render('ActionTierList empty', () => <ActionTierList sections={[]} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />).includes(EMPTY_TEXT), '區塊: no rows, the empty line')
const loadedAll = render('ActionTierSectionView loaded', () => <ActionTierSectionView section={{ ...sections[1], shown: 1 }} canLoadMore onMore={() => {}} />)
check(!loadedAll.includes('顯示更多'), '顯示更多: none once every row is loaded')

// ---- the page: no state dropdown, sections from the cached first page ----
const ActionsPage = appComponent('ActionsPage')
const actionsPage = render('ActionsPage', () => <ActionsPage />, [[['actions', { view: 'focus' }], firstPage()], [['portfolio-subsection'], { items: [], pagination: { page: 1, page_size: 20, total: 0, total_pages: 0, has_next: false, has_previous: false } }]])
check(!actionsPage.includes('value="conditional_entry"') && !text(actionsPage).includes('全部行動狀態'), '行動頁: the state dropdown is gone')
check(text(actionsPage).includes('重點 54') && text(actionsPage).includes(sentence), '行動頁: chips and the hidden line render from the first page')
check(text(actionsPage).includes('顯示 2／2 檔') && actionsPage.indexOf('今日候選') < actionsPage.indexOf('其他成立條件'), '行動頁: tier sections in tier order')

// ---- a tier with no row on the first page shows its first rows on load (#301 review M2) ----
const candidatesOnly = () => page([candidate('1712', 1), candidate('6416', 2)])
check(previewTiers(candidatesOnly()).join(',') === '2,4', `首屏: tiers 2 and 4 have rows but none on the first page, got ${previewTiers(candidatesOnly()).join(',')}`)
check(previewTiers(firstPage()).length === 0, '首屏: every listed tier already has rows on the first page')
const tier2Rows = Array.from({ length: ACTION_TIER_PREVIEW }, (_, index) => row(String(2010 + index), 2, 'conditional_entry'))
const previewPage = render('ActionsPage preview', () => <ActionsPage />, [
  [['actions', { view: 'focus' }], candidatesOnly()],
  [['actions', { view: 'focus' }, 'tier', 2, 'preview'], { ...page(tier2Rows), meta: { ...page(tier2Rows).meta, next_cursor: 'tier-2-after-5', has_more: true } }],
  [['actions', { view: 'focus' }, 'tier', 4, 'preview'], page([row('1234', 4, 'no_condition', { watchlisted: true })])],
  [['portfolio-subsection'], { items: [], pagination: {} }],
])
check(text(previewPage).includes('顯示 5／50 檔') && text(previewPage).includes('顯示更多（還有 45 檔）'), `首屏: 其他成立條件 shows its first five rows, got ${text(previewPage).slice(text(previewPage).indexOf('第 2 級'), text(previewPage).indexOf('第 2 級') + 160)}`)
check(count(previewPage, 'data-action-row=') === 2 + ACTION_TIER_PREVIEW + 1, '首屏: candidate rows, five tier-2 rows and the tier-4 row')
check(!text(previewPage).includes('顯示 0／'), '首屏: no listed tier shows 0 rows')
const loadingTier = render('ActionTierSectionView loading', () => <ActionTierSectionView section={{ tier: 2, key: 'conditional', label: '其他成立條件', shown: 50, items: [], candidateListSize: 20 }} loading canLoadMore={false} onMore={() => {}} />)
check(loadingTier.includes('aria-busy="true"') && loadingTier.includes('class="card skeleton'), '首屏: a tier whose first rows are loading shows a skeleton, so screenshots wait for it')

// ---- tier 3 接近成立: the badge, 「差：」 lines and met short names, no level (#277-B) ----
const unmet = (item: Partial<ActionNearnessItem> & { code: string; kind: string }): ActionNearnessItem => ({
  short_label: null, gap: null, position: null, actual: null, threshold: null, threshold_high: null, operator: null, ...item,
})
const nearness = (extra: Partial<ActionNearness>): ActionNearness => ({
  strategy: 'breakout_v1', label: '突破條件', near: true, unmet_count: 1, price_gap: 0, unmet: [], met_short_labels: ['族群', '法人', '融資'], ...extra,
})
const breakoutNear = nearness({
  unmet_count: 2, price_gap: 0.021,
  unmet: [
    unmet({ code: 'breakout_price', kind: 'price', short_label: '價格', gap: 0.021, position: 'below' }),
    unmet({ code: 'breakout_volume', kind: 'volume', short_label: '量能', actual: 0.8, threshold: 1.2, operator: 'gte' }),
  ],
})
const pullbackNear = nearness({
  strategy: 'pullback_v1', label: '回踩條件', price_gap: 0.012, met_short_labels: ['趨勢', '族群', '法人', '融資'],
  unmet: [unmet({ code: 'pullback_support_zone', kind: 'price', short_label: '支撐區', gap: 0.012, position: 'above' })],
})
const volumeNear = nearness({
  strategy: 'pullback_v1', label: '回踩條件', met_short_labels: ['趨勢', '族群', '法人', '融資'],
  unmet: [unmet({ code: 'pullback_volume', kind: 'volume', short_label: '量能', actual: 1.3245, threshold: 0.6, threshold_high: 1.2, operator: 'between' })],
})
check(JSON.stringify(nearCopy(breakoutNear)) === JSON.stringify({ title: '接近突破條件', lines: ['差：收盤站上前 20 日高點（還差 2.10%）', '差：量能 ≥ 1.20 倍（今日 0.80 倍）'], met: '族群、法人、融資已達成' }), `接近突破: ${JSON.stringify(nearCopy(breakoutNear))}`)
check(JSON.stringify(nearCopy(pullbackNear)?.lines) === JSON.stringify(['差：收盤回到 20 日均線支撐區（高於上緣 1.20%）']), `接近回踩: ${JSON.stringify(nearCopy(pullbackNear))}`)
check(nearCopy({ ...pullbackNear, unmet: [{ ...pullbackNear.unmet[0], position: 'below', gap: 0.005 }] })?.lines[0] === '差：收盤回到 20 日均線支撐區（低於下緣 0.50%）', '接近回踩: below the zone says 低於下緣')
check(nearCopy({ ...pullbackNear, unmet: [{ ...pullbackNear.unmet[0], position: 'inside', gap: 0 }] })?.lines[0] === '差：收盤回到 20 日均線支撐區（最近收盤已在下一交易日的區間內）', '接近回踩: inside the next session zone says so')
check(JSON.stringify(nearCopy(volumeNear)) === JSON.stringify({ title: '接近回踩條件', lines: ['差：量能 0.60～1.20 倍（今日 1.32 倍）'], met: '趨勢、族群、法人、融資已達成' }), `接近回踩量能: ${JSON.stringify(nearCopy(volumeNear))}`)
check(nearCopy(nearness({ near: false })) === null && nearCopy(null) === null, '接近: a tier 4 nearness or none is not a near card')
check(nearCopy(nearness({ unmet: [unmet({ code: 'margin_financing', kind: 'confirmation' })] }))?.lines[0] === '差：融資增加超過上限', '接近: a condition without a near sentence uses its unmet phrase')

const nearPage = page([
  row('2010', 2, 'conditional_entry', { trigger_price: 30, invalid_price: 28, target_1: 33 }),
  row('0050', 2, 'conditional_entry', { trigger_price: 30, invalid_price: 28, target_1: 33, instrument: { ...action('0050', 'ETF', 'x').instrument, instrument_type: 'etf' } }),
  // The summary's own levels are present on purpose: a near row must still not show them.
  row('1295', 3, 'no_condition', { nearness: volumeNear, trigger_price: 45.55, invalid_price: 44.12, target_1: 49.99 }),
  row('2330', 3, 'no_condition', { nearness: breakoutNear }),
  row('1234', 4, 'no_condition', { nearness: nearness({ near: false }), primary_reason: { label: '突破條件差 3 項：價格、量能、法人', scope: 'breakout' } }),
  row('5678', 4, 'no_condition', { nearness: null, primary_reason: { label: '回踩條件差 1 項：趨勢', scope: 'pullback' } }),
], {
  candidate_list_size: 20,
  tiers: summary().tiers.map((tier) => ({ ...tier, shown: tier.tier === 2 ? 2 : tier.tier === 3 ? 2 : tier.tier === 4 ? 2 : 0 })),
})
const nearList = render('ActionTierList near', () => <ActionTierList sections={tierSections(nearPage)} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />)
const tierMarkup = (tier: number) => nearList.slice(nearList.indexOf(`data-tier="${tier}"`), nearList.indexOf('</section>', nearList.indexOf(`data-tier="${tier}"`)))
const near = tierMarkup(3)
check(count(near, 'data-action-row=') === 2 && count(near, 'data-action-card=') === 2, '接近成立: one row and one card per near stock')
for (const line of ['接近回踩條件', '差：量能 0.60～1.20 倍（今日 1.32 倍）', '趨勢、族群、法人、融資已達成', '接近突破條件', '差：收盤站上前 20 日高點（還差 2.10%）', '族群、法人、融資已達成', '差哪個條件']) check(text(near).includes(line), `接近成立: shows 「${line}」`)
check(count(near, '>差：') === 6, `接近成立: every 「差：」 line in the table and the card, got ${count(near, '>差：')}`)
check(count(near, NEAR_RESEARCH_LINK) === 4 && !near.includes('>策略總表 →<'), '接近成立: the link says 價位見策略總表 →')
check(!/level-(entry|stop|target)/.test(near) && !near.includes('candidate-mini-levels'), '接近成立: no level cell or level box')
check(!/45\.55|44\.12|49\.99/.test(near) && !near.includes('單位：價格'), '接近成立: none of the row levels, no level unit note')
check(near.includes('class="badge badge-primary badge-compact">接近回踩條件'), `接近成立: a primary badge, got ${near.slice(near.indexOf('接近回踩') - 80, near.indexOf('接近回踩'))}`)
const conditional = tierMarkup(2)
check(text(conditional).includes('條件成立，未進今日候選前 20') && text(conditional).includes('條件成立，ETF 不列入候選評分'), `其他成立條件: why it is not a candidate, got ${text(conditional).slice(0, 300)}`)
// #490: a conditional stock the run left out for the liquidity floor says so on its row and card, never like a candidate.
const thinLiquidity = { average_volume_lots_20d: 32.4, minimum_lots: 1000, state: 'ok', below_minimum: true, exclusion: 'low_volume', data_as_of: '2026-10-22', score_version: 'candidate_score_v6', unit: 'lots' as const }
const thinPage = page([row('6666', 2, 'conditional_entry', { trigger_price: 30, invalid_price: 28, target_1: 33, liquidity: thinLiquidity })], {
  candidate_list_size: 20,
  tiers: summary().tiers.map((tier) => ({ ...tier, shown: tier.tier === 2 ? 1 : 0 })),
})
const thinList = render('ActionTierList liquidity floor', () => <ActionTierList sections={tierSections(thinPage)} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />)
check(count(text(thinList), '條件成立，20 日均量 32 張，低於 1,000 張門檻，不列候選') === 2, `其他成立條件: the floor note on the row and the card, got ${text(thinList).slice(0, 300)}`)
check(!text(thinList).includes('未進今日候選前'), '其他成立條件: a stock left out for the floor is not called cut by rank')
const observation = tierMarkup(4)
check(text(observation).includes('突破條件差 3 項：價格、量能、法人') && text(observation).includes('回踩條件差 1 項：趨勢'), '其他觀察: the 差 N 項 line')
check(count(observation, CONDITIONS_PENDING_TEXT) === 2, `其他觀察: 條件明細尚未產生 only without a strategy_levels row (table and card), got ${count(observation, CONDITIONS_PENDING_TEXT)}`)

// ---- phone cards: CardList without its ten-card fold, the close on the title row (DESIGN_SYSTEM §5.1) ----
const twelve = Array.from({ length: 12 }, (_, index) => row(String(3000 + index), 3, 'no_condition', { nearness: volumeNear }))
const twelvePage = page(twelve, { tiers: summary().tiers.map((tier) => ({ ...tier, shown: tier.tier === 3 ? 12 : 0 })) })
const phone = render('ActionTierList phone', () => <ActionTierList sections={tierSections(twelvePage)} loadingTiers={new Set()} canLoadMore={() => true} onMore={() => {}} />)
check(phone.includes('class="card-list action-cards"') && count(phone, 'data-action-card=') === 12 && !phone.includes('card-list-rest'), '手機卡片: CardList, every loaded row a card, no 顯示其餘 fold (the tier pages instead)')
check(/<div class="action-card-head"><div class="action-card-title">.*?<\/div><div class="action-card-price">21\.10<span class="action-change positive">\+2\.43%<\/span><\/div><\/div>/.test(phone), '手機卡片: name and badge on the left, the close and change on the right of the title row')
// Issue 649: a phone card shows the name and status, the close, the levels (tier 3: the 差 lines; tiers 4–5: the note), the
// day and the link; market · type (with the candidate rank), tier 2's line and tier 3's met line are in its 更多 fold.
const FOLD = '<details class="action-card-more">'
const cardsOf = (markup: string) => markup.split('data-action-card=').slice(1).map((card) => card.slice(0, card.indexOf('</article>')))
const shown = (card: string) => card.slice(0, card.indexOf(FOLD)) + card.slice(card.indexOf('</details>'))
const folded = (card: string) => card.slice(card.indexOf(FOLD), card.indexOf('</details>'))
const nearCards = cardsOf(near), conditionalCards = cardsOf(conditional), observationCards = cardsOf(observation), candidateCards = cardsOf(list)
const allCards = [...nearCards, ...conditionalCards, ...observationCards, ...candidateCards]
check(allCards.length === 10 && allCards.every((card) => count(card, `${FOLD}<summary>更多</summary>`) === 1), `手機卡片: every card has one 更多 fold, got ${allCards.length}`)
check(allCards.every((card) => !/上市 · |上櫃 · /.test(text(shown(card))) && /上市 · |上櫃 · /.test(text(folded(card)))), '手機卡片: market · type only in 更多')
check(candidateCards.some((card) => text(folded(card)).includes('#1 · ')) && candidateCards.every((card) => !/#\d+ · /.test(text(shown(card)))), '手機卡片: the candidate rank is in 更多 with market · type')
check(nearCards.every((card) => !text(shown(card)).includes('已達成') && text(folded(card)).includes('已達成') && text(shown(card)).includes('差：')), '手機卡片: tier 3 shows the 差 lines, the met line is in 更多')
check(conditionalCards.every((card) => !text(shown(card)).includes('條件成立，') && text(folded(card)).includes('條件成立，') && card.includes('candidate-mini-levels')), '手機卡片: tier 2 shows the levels, why it is not a candidate is in 更多')
check(observationCards.every((card) => text(shown(card)).includes('差 ') && !text(folded(card)).includes('差 ')), '手機卡片: tiers 4–5 keep their note in view')
check(allCards.every((card) => /資料 2026\/10\/22<\/div><details class="action-card-more">[^]*<\/details><a [^>]*class="text-link"/.test(card)), '手機卡片: the foot is the day (no page date known), 更多, then the link')

// ---- 我的庫存: one line without holdings, the full section with them ----
const PortfolioSubsection = appComponent('PortfolioSubsection')
const emptyPortfolio = render('PortfolioSubsection empty', () => <PortfolioSubsection />, [[['portfolio-subsection'], { items: [], pagination: {} }]])
check(emptyPortfolio.includes('class="card portfolio-line"') && text(emptyPortfolio).includes('尚未建立庫存。') && !removedCopyIn(emptyPortfolio).length, `庫存一行: no holdings, one line without the ordering note (Issue 732, N-1): ${removedCopyIn(emptyPortfolio).join('、')}`)
check(!emptyPortfolio.includes('portfolio-subsection') && emptyPortfolio.includes('新增庫存'), '庫存一行: not the full panel, the form still opens')
const position = { id: 1, instrument: { exchange: 'TWSE', symbol: '2330', name: '台積電' }, shares: 1000, shares_exact: true, average_cost: 900, stop_price: 850, portfolio_value_status: {}, portfolio_quote: null, market_value: null, unrealized_pnl: null, valuation_status: 'unavailable' } as unknown as Position
const fullPortfolio = render('PortfolioSubsection held', () => <PortfolioSubsection />, [[['portfolio-subsection'], { items: [position], pagination: {} }]])
check(fullPortfolio.includes('class="panel portfolio-subsection"') && fullPortfolio.includes('position-card') && !fullPortfolio.includes('portfolio-line'), '庫存: holdings show the full section')
// Issue 732 (3-8, N-1, N-2): the holding keeps its shares, cost, close, value and record date; the audit notes, the
// .000000 times, the ordering note and the formulas in the labels left.
check(!removedCopyIn(fullPortfolio).length, `庫存: removed copy is back: ${removedCopyIn(fullPortfolio).join('、')}`)
check(text(fullPortfolio).includes('本地行情與試算') && text(fullPortfolio).includes('市值本地試算（報價幣別元）') && text(fullPortfolio).includes('未實現損益本地試算（報價幣別元）') && text(fullPortfolio).includes('記錄日期'), `庫存: the local quote fold keeps its values, got ${text(fullPortfolio)}`)

// ---- /actions/:exchange/:symbol is the research tab; the stock page tab follows ?tab= ----
const redirect = (AppModule as unknown as { actionDetailRedirectPath: (exchange: string, symbol: string) => string }).actionDetailRedirectPath
check(redirect('TWSE', '2330') === '/stocks/TWSE/2330?tab=research', `轉址: /actions/TWSE/2330 → ${redirect('TWSE', '2330')}`)
check(parseStockTab('research') === 'research' && parseStockTab(null) === 'chart' && parseStockTab('nope') === 'chart', '個股分頁: ?tab= opens that tab, else 圖表')
check(stockTabSearch(new URLSearchParams('as_of=2026-10-21'), 'news').toString() === 'as_of=2026-10-21&tab=news', '個股分頁: switching writes ?tab= and keeps as_of')
check(stockTabSearch(new URLSearchParams('tab=news'), 'chart').toString() === '', '個股分頁: the default tab is not written')

// ---- today: the holding line counts every holding, not the first 8 actions (#297 review L1) ----
const quiet = Array.from({ length: 8 }, (_, index) => action(String(1101 + index), `持倉${index}`, 'hold_observe', { held: true }))
const ninth = action('9999', '第九檔', 'reduce_exit', { held: true })
// Issue 1665: the alert reads /home/holdings (every holding, ordered by risk), the header /home/summary.
const homeSummary = { as_of: '2026-10-22', mode: 'official', scan_scope: '', market: { instruments: 1, bars: 1, groups: 0, source: 'official' }, data_quality: { latest_run: 'success', latest_run_source: null, latest_run_date: null, latest_run_records: 0, data_as_of: null, error: null, updated_at: null } } as unknown as HomeSummary
const homeHoldings: HomeHoldings = { as_of: '2026-10-22', holding_actions: [ninth, ...quiet] }
const TodayPage = appComponent('TodayPage')
const today = render('TodayPage', () => <TodayPage />, [[['home-summary'], homeSummary], [['home-holdings'], homeHoldings]])
check(text(today).includes('持倉風險 1 檔：9999 第九檔：減碼／退場條件'), `今日持倉提示列: reads holding_actions, got ${text(today).slice(0, 400)}`)

// #475: no close on the previous session reads the candidate page's words on the action list (the home compact card left with 關注標的, Issue 493).
const noChange = (status: string) => row('1104', 2, 'conditional_entry', { price_change: null, price_change_pct: null, previous_close: null, price_change_status: status })
check(actionClose(noChange('no_previous_close')).change === '前一交易日無收盤', `action list no previous close: ${actionClose(noChange('no_previous_close')).change}`)
check(actionClose(noChange('first_trading_day')).change === '掛牌首日', `action list first trading day: ${actionClose(noChange('first_trading_day')).change}`)
check(actionClose(noChange('unverified')).change === '漲跌待核實' && actionClose(row('1101', 2, 'conditional_entry')).change === '+2.43%', 'other statuses keep 漲跌待核實 and a known change')

if (failures.length) throw new Error(`${failures.length} of ${checks} action-tier checks failed:\n- ${failures.join('\n- ')}`)
