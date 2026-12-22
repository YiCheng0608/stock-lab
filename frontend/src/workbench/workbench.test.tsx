import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { APP_ROUTES } from '../App'
import { MAIN_NAV } from '../components/Navbar'
import { VERSIONED_QUERY_ROOTS } from '../dataCache'
import { returnTarget } from '../returnMemory'
import { ThemesBoardView } from '../themes/ThemeViews'
import { D, RANKED as RANKED_STATUS, SELECTED, flowResponse, group, hotResponse, mineResponse, mineStock } from './workbench.fixtures'
import { WorkbenchLink } from './WorkbenchLink'
import { WorkbenchPage } from './WorkbenchPage'
import {
  AI_MARK,
  GROUPS_FAILED,
  GROUPS_LOADING,
  GROUPS_NO_DATE,
  GROUPS_NONE,
  NO_REPRESENTATIVES,
  TURNOVER_ALL_MISSING,
  historyMissing,
  listStateText,
  MINE_EMPTY,
  SECTIONS,
  SHARE_MISSING,
  STRENGTH_MISSING,
  WORKBENCH_QUERY_KEYS,
  boardEmptyText,
  changeMissing,
  changeText,
  mineIndex,
  parseView,
  shareText,
  sortGroups,
  statusDetailText,
  topGroups,
  viewSearch,
} from './workbench'

// 選股工作台 (Issue 1711; docs/spec/workbench.md, UI_COPY_SPEC §19): the four blocks in order, each loading and failing
// alone; the URL's board, window and sort; 「—」 and why instead of 0; one AI mark; 我的 N 檔 from /mine only, and the
// shared queries' keys carry nothing personal.
const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }
const text = (markup: string) => markup.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const count = (haystack: string, needle: string) => haystack.split(needle).length - 1

type Seed = Array<[readonly unknown[], unknown]>
function page(location: string, seed: Seed = [], errors: Array<readonly unknown[]> = []) {
  // retryOnMount false: a seeded failure stays failed on mount instead of turning into a new load.
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false, retryOnMount: false } } })
  for (const [key, data] of seed) client.setQueryData([...key], data)
  for (const key of errors) client.getQueryCache().build(client, { queryKey: [...key] }).setState({ status: 'error', error: new Error('API 500'), fetchStatus: 'idle' })
  const markup = renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}><WorkbenchPage /></StaticRouter></QueryClientProvider>)
  return { markup, client }
}
const ALL: Seed = [[WORKBENCH_QUERY_KEYS.flow, flowResponse()], [WORKBENCH_QUERY_KEYS.hotStocks, hotResponse()], [WORKBENCH_QUERY_KEYS.mine, mineResponse()]]
const section = (markup: string, id: string) => {
  const start = markup.indexOf(`data-section="${id}"`)
  const next = Object.values(SECTIONS).map((item) => markup.indexOf(`data-section="${item.id}"`)).filter((at) => at > start).sort((a, b) => a - b)[0]
  return start < 0 ? '' : markup.slice(start, next ?? markup.length)
}

// ---- the URL (AC-1) ----
const defaults = parseView(new URLSearchParams(''))
check(defaults.board === 'industry' && defaults.window === 5 && defaults.sort === 'rank', `defaults: ${JSON.stringify(defaults)}`)
const parsed = parseView(new URLSearchParams('board=theme&window=20&sort=change'))
check(parsed.board === 'theme' && parsed.window === 20 && parsed.sort === 'change', `parsed: ${JSON.stringify(parsed)}`)
check(JSON.stringify(parseView(new URLSearchParams('board=x&window=7&sort=y'))) === JSON.stringify(defaults), 'unknown values read as the defaults')
check(viewSearch(new URLSearchParams('x=1'), defaults).toString() === 'x=1', 'the defaults write nothing; other parameters stay')
check(viewSearch(new URLSearchParams(''), { board: 'theme', window: 10, sort: 'mine' }).toString() === 'board=theme&window=10&sort=mine', 'a view writes ?board=&window=&sort=')

// ---- the four blocks, in order, each alone (AC-1) ----
const full = page('/workbench', ALL).markup
const order = Object.values(SECTIONS).map((item) => full.indexOf(`data-section="${item.id}"`))
check(order.every((at) => at >= 0) && order.every((at, index) => index === 0 || at > order[index - 1]), `我的關注 → 族群資金流 → 輪動 → 熱門股: ${order.join(',')}`)
check(full.includes('<h1>選股工作台</h1>'), 'the page title')
const onlyFlow = page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, flowResponse()]]).markup
check(text(section(onlyFlow, SECTIONS.mine.id)).includes(SECTIONS.mine.loading) && text(section(onlyFlow, SECTIONS.hot.id)).includes(SECTIONS.hot.loading), 'mine and hot load on their own')
check(text(section(onlyFlow, SECTIONS.flow.id)).includes('半導體業') && text(section(onlyFlow, SECTIONS.rotation.id)).includes('航運業'), 'flow and rotation draw while the others load')
const failed = page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, flowResponse()]], [WORKBENCH_QUERY_KEYS.hotStocks, WORKBENCH_QUERY_KEYS.mine]).markup
check(section(failed, SECTIONS.hot.id).includes(`aria-label="${SECTIONS.hot.retry}"`) && section(failed, SECTIONS.mine.id).includes(`aria-label="${SECTIONS.mine.retry}"`), 'a failed block has its own retry')
check(!section(failed, SECTIONS.flow.id).includes('重試') && text(section(failed, SECTIONS.flow.id)).includes('半導體業'), 'the flow block is not touched by the others failing')

// ---- 族群資金流 and 輪動 (AC-2: 「—」 and why, never 0) ----
const flow = section(full, SECTIONS.flow.id)
const rotation = section(full, SECTIONS.rotation.id)
check(shareText(0.0821) === '8.21' && shareText(null) === null && changeText(0.42) === '+0.42' && changeText(-0.8) === '-0.80' && changeText(0.001) === '0.00', 'number text')
check(text(rotation).includes(changeMissing(5)) && text(rotation).includes(STRENGTH_MISSING), `missing values say why: ${text(rotation).slice(0, 400)}`)
// A null share is the day's missing total only when the day has none (otherwise no member had a turnover, review 3).
const noTotal = section(page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, flowResponse({ total_turnover: null })]]).markup, SECTIONS.rotation.id)
check(text(noTotal).includes(SHARE_MISSING) && !text(noTotal).includes(TURNOVER_ALL_MISSING), `no total on T: 當天沒有成交總額: ${text(noTotal).slice(0, 400)}`)
check(text(flow).includes('流入') && text(flow).includes('電腦及週邊設備業 +1.20') && text(flow).includes('流出') && text(flow).includes('生技醫療業 -0.80'), 'inflow and outflow')
check(text(flow).includes('名次：熱門族群分數') && !/hot_group_v1|theme_heat_v1|workbench_flow_v1/.test(text(full)), 'the source line is in Chinese, no version code')
const flowRows = [...flow.matchAll(/<tr data-group="([^"]+)"/g)].map((match) => match[1])
check(JSON.stringify(flowRows) === JSON.stringify(['ind-semi', 'ind-pc', 'ind-ship']), `熱門前 5 are the ranked groups only: ${flowRows.join(',')}`)
const themeFlow = page('/workbench?board=theme', ALL).markup
check(text(section(themeFlow, SECTIONS.flow.id)).includes('無資料（2026/12/18 沒有題材熱度名次）'), `a board without ranks reads 無資料 with why: ${text(section(themeFlow, SECTIONS.flow.id)).slice(0, 200)}`)
check(text(section(themeFlow, SECTIONS.rotation.id)).includes('矽光子') && text(section(themeFlow, SECTIONS.rotation.id)).includes('未排名'), 'the theme board still lists its groups, unranked')
check(boardEmptyText({ empty_reason: 'no_hot_group_v1', rank_source: 'hot_group_v1' }, null) === '無資料（沒有熱門族群分數名次）', 'no date, no date in the sentence')
const empty = page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, flowResponse({ empty_reason: 'no_taiex_session', data_date: null, boards: {} })]]).markup
check(text(section(empty, SECTIONS.flow.id)).includes('無資料 沒有加權指數的交易日') && !text(section(empty, SECTIONS.flow.id)).includes('無資料（'), 'no TAIEX session at all, 無資料 said once')
const window20 = section(page('/workbench?window=20', ALL).markup, SECTIONS.rotation.id)
check(text(window20).includes('占比變化 20 日（百分點）') && text(window20).includes('+1.05') && text(window20).includes('20 日相對（%）'), 'the window picks Δ and RS')

// ---- sorting (AC-1, AC-3) ----
const groups = flowResponse().boards.industry!.groups
const mine = mineIndex(mineResponse())
check(sortGroups(groups, { sort: 'rank', window: 5 }, mine).map((item) => item.group_id).join(',') === 'ind-semi,ind-pc,ind-ship,ind-bio', 'by rank: the answer\'s order')
check(sortGroups(groups, { sort: 'change', window: 5 }, mine).map((item) => item.group_id).join(',') === 'ind-pc,ind-semi,ind-bio,ind-ship', 'by change: largest first, no data last')
const withMine = [group('a', 'A', 1), group('b', 'B', 2), group('ind-pc', 'PC', 3)]
check(sortGroups(withMine, { sort: 'mine', window: 5 }, mine).map((item) => item.group_id).join(',') === 'ind-pc,a,b', '我的先: groups with my stocks first')
check(topGroups(flowResponse().boards.industry!, 'mine', mine).map((item) => item.group_id).join(',') === 'ind-semi,ind-pc,ind-ship', 'top 5 mine first keeps the answer order among mine')

// ---- personal (AC-3) ----
check(mine.groups.get('th-ai') === 2 && mine.groups.get('ind-pc') === 1 && mine.stocks.has(3), 'mine counts my stocks per group')
check(text(flow).includes('半導體業 我的 1 檔') && text(rotation).includes('電腦及週邊設備業 我的 1 檔'), 'groups with my stocks say 我的 N 檔')
check(!text(section(page('/workbench', ALL.slice(0, 2)).markup, SECTIONS.flow.id)).includes('我的'), 'without /mine, no personal mark')
check(JSON.stringify(WORKBENCH_QUERY_KEYS) === JSON.stringify({ flow: ['workbench-flow'], hotStocks: ['workbench-hot-stocks'], mine: ['workbench-mine'] }), 'the query keys')
const { client } = page('/workbench?board=theme&sort=mine', ALL)
const keys = client.getQueryCache().getAll().map((query) => JSON.stringify(query.queryKey)).sort()
check(JSON.stringify(keys) === JSON.stringify(['["home-summary"]', '["workbench-flow"]', '["workbench-hot-stocks"]', '["workbench-mine"]']), `the shared keys carry no personal parameter, nor the view: ${keys.join(' ')}`)
check(VERSIONED_QUERY_ROOTS.has('workbench-flow') && VERSIONED_QUERY_ROOTS.has('workbench-hot-stocks') && !VERSIONED_QUERY_ROOTS.has('workbench-mine'), 'flow and hot-stocks are shared versioned answers; mine is not')
const mineBlock = section(full, SECTIONS.mine.id)
check(text(mineBlock).includes('2382 廣達') && text(mineBlock).includes('持股') && text(mineBlock).includes('自選') && text(mineBlock).includes('追蹤'), 'mine: stocks and their sources')
check(text(mineBlock).includes('電腦及週邊設備業') && text(mineBlock).includes('AI 伺服器'), 'mine: the industry and theme by name')
const noMine = section(page('/workbench', [...ALL.slice(0, 2), [WORKBENCH_QUERY_KEYS.mine, mineResponse([])]]).markup, SECTIONS.mine.id)
check(text(noMine).includes(MINE_EMPTY) && !noMine.includes('<table') && !noMine.includes('empty-state'), 'no holdings, plans or watchlist: one line')

// ---- 熱門股名單狀態 (AC-2: one AI mark, the list date, selected links to /ai-picks, no prices) ----
const hot = section(full, SECTIONS.hot.id)
check(count(text(section(full, SECTIONS.mine.id)), AI_MARK) === 1 && count(text(hot), AI_MARK) === 1 && count(text(full), AI_MARK) === 2, `「AI 推論」 once in each block reading the AI lists (我的關注, 熱門股): ${count(text(full), AI_MARK)}`)
check(count(text(section(full, SECTIONS.flow.id)) + text(section(full, SECTIONS.rotation.id)), AI_MARK) === 0, 'the rule-computed blocks carry no inference mark')
check(text(section(full, SECTIONS.mine.id)).includes('AI 短線名單、AI 波段名單') && text(section(full, SECTIONS.mine.id)).includes(`名單日 ${D.replace(/-/g, '/')}`), 'mine: the AI lists in the source line and the list date')
check(text(hot).includes(`名單日 ${D.replace(/-/g, '/')}`), 'the list date')
check(text(hot).includes('短線：今日新單') && text(hot).includes('波段：今日失敗：AI 判讀逾時'), 'the lists\' states of the day')
check(hot.includes('href="/ai-picks?kind=short"') && text(hot).includes('入選 第 2 名'), 'a selected row links to /ai-picks')
check(text(hot).includes('今天名單未產出（AI 判讀逾時）') && text(hot).includes('池內第 12 名，AI 未挑'), 'the statuses as the API wrote them')
check(text(hot).includes('2382 廣達 我的'), 'my stock among the representatives is marked')
check(text(hot).includes('限額 候選池名額已滿／同題材名額已滿') && !/theme_cap|\bcap\b/.test(text(hot)), 'a capped status in words, no code')
check(!/進場|停損|目標價|價位/.test(text(hot)), 'no prices in the hot block')
const hotEmpty = section(page('/workbench', [[WORKBENCH_QUERY_KEYS.hotStocks, hotResponse({ empty_reason: 'no_ai_list_reading', session_date: null, data_date: null, boards: {} })]]).markup, SECTIONS.hot.id)
check(text(hotEmpty).includes('無資料 還沒有任何一天的名單判讀') && text(hotEmpty).includes('名單日 未提供'), 'no list day at all')

check(statusDetailText({ code: 'cap', label: '限額', detail: 'cap／theme_cap' }) === '候選池名額已滿／同題材名額已滿', 'pool codes in words')
check(statusDetailText({ code: 'risk', label: '風險', detail: '第 3 名，價位未顯示（risk_reward_below_min）' }) === '第 3 名，價位未顯示（風險報酬比未達門檻）', 'the risk check in words')
check(statusDetailText(RANKED_STATUS) === RANKED_STATUS.detail, 'other details as the API wrote them')

// ---- review 1: mine's industry and theme say why they are empty ----
const MINE_ODD: Seed = [[WORKBENCH_QUERY_KEYS.mine, mineResponse([mineStock(), mineStock({ instrument_id: 7, symbol: '9999', name: '無族群', industry_ids: [], theme_ids: null, status: { short: SELECTED, hold: SELECTED } })])]]
const flowFailed = section(page('/workbench', [...MINE_ODD, [WORKBENCH_QUERY_KEYS.hotStocks, hotResponse()]], [WORKBENCH_QUERY_KEYS.flow]).markup, SECTIONS.mine.id)
check(text(flowFailed).includes(GROUPS_FAILED) && !text(flowFailed).includes(GROUPS_LOADING), `flow failed, mine fine: the group cells say the groups could not load: ${text(flowFailed).slice(0, 300)}`)
check(text(flowFailed).includes(GROUPS_NONE) && text(flowFailed).includes(GROUPS_NO_DATE), 'an empty id list and a null one say their own reason, whatever flow does')
const flowLoading = section(page('/workbench', MINE_ODD).markup, SECTIONS.mine.id)
check(text(flowLoading).includes(GROUPS_LOADING) && !text(flowLoading).includes(GROUPS_FAILED), 'flow still loading: 族群資料載入中…')
const flowFine = section(page('/workbench', [...MINE_ODD, [WORKBENCH_QUERY_KEYS.flow, flowResponse()]]).markup, SECTIONS.mine.id)
check(text(flowFine).includes('電腦及週邊設備業') && !text(flowFine).includes(GROUPS_FAILED) && !text(flowFine).includes(GROUPS_LOADING), 'flow there: the names')

// ---- review 3: all members without a turnover is no share, not 0 (the API's null since workbench_flow_v2, #1734) ----
const noTurnover = flowResponse()
const deadGroup = group('ind-dead', '全缺業', 1, {
  share: null, share_change_pp_5: null, share_change_pp_10: null, share_change_pp_20: null,
  trend_5: 'no_data', trend_10: 'no_data', trend_20: 'no_data', members: 4, turnover_missing: 4,
})
// turnover_missing counts members with T's close only: one halted on T and one without a turnover is 1 of 2, a lone
// halted member 0 of 1; the share is null all the same (PR 1735 review 7909103375 必修 1).
const halted = { share: null, share_change_pp_5: null, share_change_pp_10: null, share_change_pp_20: null, trend_5: 'no_data', trend_10: 'no_data', trend_20: 'no_data' } as const
noTurnover.boards.industry!.groups = [
  deadGroup,
  group('ind-half', '半缺業', 2, { members: 12, turnover_missing: 2 }),
  group('ind-halt', '停牌業', 3, { ...halted, members: 2, turnover_missing: 1 }),
  group('ind-halt1', '單檔停牌業', 4, { ...halted, members: 1, turnover_missing: 0 }),
]
const deadFlow = page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, noTurnover]]).markup
const rowOf = (block: string, id: string) => { const at = block.indexOf(`data-group="${id}"`); return at < 0 ? '' : block.slice(at, block.indexOf('</tr>', at)) }
for (const id of ['ind-dead', 'ind-halt', 'ind-halt1']) {
  for (const sectionId of [SECTIONS.flow.id, SECTIONS.rotation.id]) {
    const row = rowOf(section(deadFlow, sectionId), id)
    check(text(row).includes(TURNOVER_ALL_MISSING) && text(row).includes('—') && !text(row).includes(SHARE_MISSING) && !text(row).includes(changeMissing(5)) && !text(row).includes('檔無成交金額') && !/>0\.00</.test(row), `${sectionId} ${id}: a group with no member turnover on T shows 「—」 and why, not 0.00 or another reason: ${text(row)}`)
  }
  for (const window of [10, 20] as const) {
    const row = rowOf(section(page(`/workbench?window=${window}`, [[WORKBENCH_QUERY_KEYS.flow, noTurnover]]).markup, SECTIONS.rotation.id), id)
    check(text(row).includes(TURNOVER_ALL_MISSING) && !text(row).includes(changeMissing(window)) && !/>0\.00</.test(row), `window ${window} ${id}: the null Δ of a group with no member turnover says why: ${text(row)}`)
  }
}
check(sortGroups(noTurnover.boards.industry!.groups, { sort: 'change', window: 5 }, mineIndex(mineResponse())).map((item) => item.group_id).join(',') === 'ind-half,ind-dead,ind-halt,ind-halt1', 'by change: groups with no member turnover are no data, last')
check(text(section(deadFlow, SECTIONS.rotation.id)).includes('半缺業') && text(section(deadFlow, SECTIONS.rotation.id)).includes('2 檔無成交金額'), 'some members without a turnover: said on the row')
check(text(section(page('/workbench', [[WORKBENCH_QUERY_KEYS.flow, flowResponse({ sessions: ['2026-12-17', '2026-12-18'] })]]).markup, SECTIONS.rotation.id)).includes(historyMissing(5)), 'a short TAIEX history says so instead of 「成員不足」')

// ---- review 4: hot stocks as cards (folded past 10), a group without a representative still listed ----
const manyHot = hotResponse()
const baseGroup = manyHot.boards.industry!.groups[0]
manyHot.boards.industry!.groups = [1, 2, 3, 4].map((rank) => ({ ...baseGroup, group_id: `g${rank}`, name: `族群${rank}`, rank, representatives: [1, 2, 3].map((n) => ({ ...baseGroup.representatives[0], instrument_id: rank * 10 + n, symbol: `${rank}${n}00` })) }))
manyHot.boards.industry!.groups.push({ group_id: 'g5', name: '空族群', rank: 5, representatives: [] })
const many = section(page('/workbench', [[WORKBENCH_QUERY_KEYS.hotStocks, manyHot]]).markup, SECTIONS.hot.id)
check(many.includes('card-list workbench-cards workbench-hot-cards') && text(many).includes('顯示其餘 3 檔'), `narrow: a CardList, 13 cards fold after 10: ${(text(many).match(/顯示其餘 \d+ 檔/) ?? ['none'])[0]}`)
check(count(many, 'data-group-row="g5"') === 2 && text(many).includes('空族群') && text(many).includes(NO_REPRESENTATIVES), 'a group without representatives keeps its row and card with why')
check(listStateText({ lists: { short: { ...hotResponse().lists.short!, briefing: null, reason_text: null, status: 'failed' } } }, 'short') === '短線：失敗' && listStateText({ lists: {} }, 'hold') === '波段：—', 'the list state falls back to words, never a code')

// ---- no order wording, no explanation paragraph (AC-2) ----
check(!/買進|買入|賣出|下單|掛單|建議|加碼|減碼/.test(text(full)), 'no order wording on the page')
check(count(full, '<summary>') === 1 && full.includes('<summary>資料說明</summary>') && count(full, '<p class="small-note') === count(full, '<p class="small-note workbench-source'), 'no explanation: the shared header\'s 資料說明 only, small lines are the source lines')
check(!/0\.00<\/span><span class="workbench-reason/.test(full), 'a missing value is not drawn as 0')

// ---- wiring: route, not in the navbar, the entries, the way back ----
check(APP_ROUTES.some((route) => route.path === '/workbench'), 'the /workbench route')
check(!MAIN_NAV.some((item) => item.to.startsWith('/workbench')), 'not in the main navigation')
const link = (board?: string) => renderToStaticMarkup(<StaticRouter location="/"><WorkbenchLink board={board} /></StaticRouter>)
check(link().includes('href="/workbench"') && link('theme').includes('href="/workbench?board=theme"') && link('heat').includes('href="/workbench"'), 'the entry keeps the board')
const themes = renderToStaticMarkup(<StaticRouter location="/themes?board=theme"><ThemesBoardView board="theme" onBoardChange={() => undefined} search="" onSearchChange={() => undefined} data={undefined} loading error={null} /></StaticRouter>)
check(themes.includes('href="/workbench?board=theme"'), 'the theme page header has the entry')
check(returnTarget({ path: '/workbench?board=theme&sort=mine' }).label === '選股工作台' && returnTarget({ path: '/workbench?board=theme&sort=mine' }).back, 'the stock page goes back to the workbench as it was')

if (failures.length) throw new Error(`workbench: ${failures.length}/${checks} checks failed\n${failures.join('\n')}`)
console.log(`workbench ${checks} checks passed`)
