import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'

import { APP_ROUTES, actionRequestFilters, actionsFirstPageQuery, homeGroupsSearch, stockDirectoryFromSearch, stockDirectoryQuery, stockDirectorySearch } from './App'
import { actionFiltersFromSearch, actionFiltersSearch } from './actions/actionTiers'
import { Navbar, menuEscape } from './components/Navbar'
import { appReturnMemory } from './components/useReturnMemory'
import { createAppQueryClient } from './dataCache'
import { createReturnMemory, returnLinkText, returnTarget } from './returnMemory'
import { createSuggestController, stockSearchPath } from './search'
import type { SuggestTimer, Suggestion } from './search'
import { ReturnLink } from './stock/StockPage'

// Issue 1667: phone navigation. AC-2 the keyboard path navbar search → stock page → back to the list; AC-3 back to a
// list keeps its filters, sort, page and scroll and asks nothing again; AC-1's static half: every main touch target class
// gets --touch-target on phones (the pixels are measured by page_checks in CI verify).

// The frontend ships no Node typings; scripts/ci-test.cjs runs this module under Node, so declare what it uses.
declare const require: (id: string) => unknown
declare const __dirname: string
const fs = require('node:fs') as { readFileSync(file: string, encoding: 'utf8'): string }
const path = require('node:path') as { join(...parts: string[]): string }

const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }

function render(location: string, element: ReactElement, client = new QueryClient()): string {
  try {
    return renderToStaticMarkup(<QueryClientProvider client={client}><StaticRouter location={location}>{element}</StaticRouter></QueryClientProvider>)
  } catch (error) {
    checks++
    failures.push(`${location}: render failed (${error instanceof Error ? error.message.split('\n')[0] : String(error)})`)
    return ''
  }
}
const routeElement = (path: string) => APP_ROUTES.find((route) => route.path === path)!.element
const params = (search: string) => new URLSearchParams(search)

const row = (symbol: string) => ({
  exchange: 'TWSE', symbol, name: `示範${symbol}`, instrument_type: 'stock', latest_price: 100, price_as_of: '2026-12-18',
  action_state: 'no_signal', action_label_zh: '暫無條件',
})
const directoryPage = (symbols: string[]) => ({ items: symbols.map(row), meta: { total: symbols.length, page: 1, total_pages: 1, data_as_of: '2026-12-18' } })

// ---- the filters in the URL: a round trip, defaults write nothing, unknown values read as defaults ----
function urlState() {
  const state = stockDirectoryFromSearch(params('?q=%E5%8F%B0%E7%A9%8D&type=etf&watchlist=1&sort=close_desc&page=3'))
  check(JSON.stringify(state) === JSON.stringify({ search: '台積', page: 3, type: 'etf', watchlist: true, sort: 'close_desc' }), `the directory reads its filters from the URL: ${JSON.stringify(state)}`)
  check(stockDirectorySearch(state) === '?q=%E5%8F%B0%E7%A9%8D&type=etf&watchlist=1&sort=close_desc&page=3', `and writes them back the same: ${stockDirectorySearch(state)}`)
  const defaults = stockDirectoryFromSearch(params(''))
  check(stockDirectorySearch(defaults) === '', `the default directory has a bare URL: ${stockDirectorySearch(defaults)}`)
  const odd = stockDirectoryFromSearch(params(`?type=bond&sort=price&page=-2&watchlist=yes&q=${'9'.repeat(150)}`))
  check(odd.type === '' && odd.sort === 'type' && odd.page === 1 && !odd.watchlist && odd.search.length === 100, `unknown values read as defaults, a long query is cut: ${JSON.stringify({ ...odd, search: odd.search.length })}`)
  // The navbar's Enter lands on /stocks?q= and the directory reads the same query (Issue 602's path).
  check(stockDirectoryFromSearch(params(stockSearchPath(' 2330 ')!.split('?')[1])).search === '2330', 'the navbar search path is read by the directory')
  const watch = actionFiltersFromSearch(params('?q=9101&view=all&etf=1'))
  check(JSON.stringify(watch) === JSON.stringify({ search: '9101', view: 'all', includeEtf: true }) && actionFiltersSearch(watch) === '?q=9101&view=all&etf=1', `我的追蹤 reads and writes its filters: ${JSON.stringify(watch)}`)
  check(actionFiltersSearch(actionFiltersFromSearch(params('?view=bogus'))) === '', 'an unknown 我的追蹤 view reads as the default and writes nothing')
  const home = homeGroupsSearch(params('?list=hold'), 'theme')
  check(home.toString() === 'list=hold&groups=theme' && homeGroupsSearch(home, 'industry').toString() === 'list=hold', `the home hot-groups tab keeps the list tab: ${home}`)
}

// ---- the return memory: scroll and focus per history entry ----
function memory() {
  const m = createReturnMemory()
  const at = (key: string, pathname: string, search = '', hash = '') => ({ key, pathname, search, hash })
  check(m.visit(at('a', '/stocks'), 'POP').kind === 'keep', 'the first page keeps the browser\'s place')
  check(m.visit(at('b', '/stocks', '?type=etf'), 'REPLACE').kind === 'keep', 'a filter change (replace, same page) keeps the scroll')
  m.scrolled(1320.4)
  m.activated('/stocks/TWSE/9101')
  check(m.visit(at('c', '/stocks/TWSE/9101'), 'PUSH').kind === 'top', 'a link opens the next page at the top')
  check(returnTarget(m.previous('c')).path === '/stocks?type=etf', `the stock page knows the list it came from: ${JSON.stringify(m.previous('c'))}`)
  m.scrolled(500)
  const back = m.visit(at('b', '/stocks', '?type=etf'), 'POP')
  check(back.kind === 'restore' && back.y === 1320 && back.focusHref === '/stocks/TWSE/9101', `back to the list restores its scroll and the link used: ${JSON.stringify(back)}`)
  check(m.visit(at('d', '/watch', '', '#plan-3'), 'PUSH').kind === 'anchor', 'a link with an anchor goes to the anchor')
  const forward = m.visit(at('c', '/stocks/TWSE/9101'), 'POP')
  check(forward.kind === 'restore' && forward.y === 500, `forward again restores that page too: ${JSON.stringify(forward)}`)
  check(m.visit(at('x', '/stocks'), 'POP').kind === 'keep', 'an entry from before a reload is the browser\'s')
  const small = createReturnMemory(3)
  for (const key of ['1', '2', '3', '4']) small.visit(at(key, '/'), 'PUSH')
  check(small.entry('1') === null && small.entry('4') !== null, 'the memory keeps a bounded number of entries')
  // The back link's text names the list (UI_COPY_SPEC); other pages fall back to the directory.
  const label = (path: string | null) => returnLinkText(returnTarget(path === null ? null : { path }).label)
  check(label('/watch?view=all') === '← 回到我的追蹤' && label('/') === '← 回到今日名單' && label('/themes/12') === '← 回到族群' && label('/stocks') === '← 回到個股', 'the back link names the list it returns to')
  check(label('/stocks/TWSE/2330') === '← 回到個股' && label(null) === '← 回到個股' && !returnTarget(null).back, 'from another stock page or a fresh tab it goes to the directory')
}

// ---- AC-2: the keyboard path, navbar search → stock page → back to the list ----
const SUGGESTIONS: Suggestion[] = [{ exchange: 'TWSE', symbol: '9101', name: '示範晶圓' }, { exchange: 'TWSE', symbol: '9102', name: '示範封測' }]

async function keyboardPath() {
  // 1. Tab order: brand, menu button, the six links, then the search box, all native and none taken out of the order.
  const navbar = render('/stocks', <Navbar dataDate="2026-12-18" />)
  const focusables = [...navbar.matchAll(/<(a|button|input)\b[^>]*>/g)].map((match) => match[0])
  const order = focusables.map((tag) => (tag.startsWith('<input') ? 'search' : tag.startsWith('<button') ? 'menu' : tag.match(/href="([^"]+)"/)?.[1]))
  check(JSON.stringify(order) === JSON.stringify(['/', 'menu', '/', '/market', '/watch', '/themes', '/stocks', '/strategy', 'search']), `navbar Tab order: ${JSON.stringify(order)}`)
  check(!navbar.includes('tabindex="-1"'), 'no navbar control is taken out of the Tab order')
  check(/<input[^>]*role="combobox"[^>]*>/.test(navbar) && navbar.includes('aria-controls="navbar-menu"'), 'the search box is a combobox and the menu button names the menu')
  // 2. Typing, ↓ and Enter open the stock page.
  const timers: Array<() => void> = []
  const timer: SuggestTimer = { set: (callback) => { timers.push(callback); return timers.length }, clear: () => undefined }
  const search = createSuggestController({ fetchSuggestions: () => Promise.resolve(SUGGESTIONS), onChange: () => undefined, timer })
  search.input('91')
  timers.splice(0).forEach((run) => run())
  for (let turn = 0; turn < 5; turn++) await Promise.resolve()
  check(search.state().status === 'ready' && search.state().items.length === 2, `the suggestions load: ${JSON.stringify(search.state())}`)
  search.key('ArrowDown')
  // Esc with the list open closes the list only (NavSearch marks the key handled), the second Esc closes the menu.
  search.key('Escape')
  check(!search.state().open && !menuEscape(true, 'Escape', true) && menuEscape(true, 'Escape', false) && !menuEscape(false, 'Escape', false), 'Esc closes the suggestions first, then the menu')
  search.key('ArrowDown')
  const opened = search.key('Enter')
  check(opened.kind === 'navigate' && opened.path === '/stocks/TWSE/9101', `↓ Enter opens the highlighted stock: ${JSON.stringify(opened)}`)
  // Enter with nothing highlighted searches the directory instead.
  search.input('示範')
  check(search.key('Enter').kind === 'submit' && stockSearchPath(search.state().query) === '/stocks?q=%E7%A4%BA%E7%AF%84', 'Enter without a pick goes to the directory search')
  // 3. In the directory every card is a native link (Tab reaches it, Enter follows it).
  const client = new QueryClient()
  const listUrl = '/stocks?q=91&sort=symbol'
  client.setQueryData(stockDirectoryQuery(stockDirectoryFromSearch(params('?q=91&sort=symbol'))).queryKey, directoryPage(['9101', '9102']))
  const directory = render(listUrl, routeElement('/stocks'), client)
  const cardLinks = [...directory.matchAll(/<a class="symbol-link stock-card-name" href="([^"]+)"/g)].map((match) => match[1])
  check(JSON.stringify(cardLinks) === JSON.stringify(['/stocks/TWSE/9101', '/stocks/TWSE/9102']), `the directory's cards are links in order: ${JSON.stringify(cardLinks)}`)
  check(directory.includes('value="symbol" selected') || /<option value="symbol" selected=""/.test(directory), 'the directory shows the sort from the URL')
  // 4. The stock page's back link (Enter on it is the browser's back) names the list with its filters.
  appReturnMemory.visit({ key: 'list', pathname: '/stocks', search: '?q=91&sort=symbol', hash: '' }, 'PUSH')
  appReturnMemory.activated('/stocks/TWSE/9101')
  const backLink = render('/stocks/TWSE/9101', <ReturnLink />)
  check(backLink === '<a class="back-link" href="/stocks?q=91&amp;sort=symbol">← 回到個股</a>', `the stock page's back link returns to the filtered list: ${backLink}`)
  appReturnMemory.visit({ key: 'stock', pathname: '/stocks/TWSE/9101', search: '', hash: '' }, 'PUSH')
  const back = appReturnMemory.visit({ key: 'list', pathname: '/stocks', search: '?q=91&sort=symbol', hash: '' }, 'POP')
  check(back.kind === 'restore' && back.focusHref === '/stocks/TWSE/9101', `back on the list the focus goes to the card link used: ${JSON.stringify(back)}`)
  // 5. The focus is visible: one global :focus-visible ring; a text box shows its focus by the primary border.
  const css = fs.readFileSync(path.join(__dirname, 'styles.css'), 'utf8')
  check(/(^|\n):focus-visible \{ outline: 2px solid var\(--color-primary\); outline-offset: 2px; \}/.test(css), 'every control has the 2px primary :focus-visible ring (DESIGN_SYSTEM §8)')
  check(/\.input:focus, \.search-input:focus[^{]*\{ border-color: var\(--color-primary\); \}/.test(css), 'the search boxes show their focus by the primary border')
}

// ---- AC-1 (static): the touch-target rules exist for the main controls ----
function touchRules() {
  const css = fs.readFileSync(path.join(__dirname, 'styles.css'), 'utf8')
  const tokens = fs.readFileSync(path.join(__dirname, 'styles', 'tokens.css'), 'utf8')
  check(/--touch-target: 44px;/.test(tokens), 'tokens.css defines --touch-target: 44px')
  const block = (media: string) => {
    const start = css.lastIndexOf(`@media (max-width: ${media}) {\n  .`)
    return start < 0 ? '' : css.slice(start, css.indexOf('\n}\n', start))
  }
  const phone = block('640px')
  const menu = block('860px')
  for (const selector of ['.btn', '.secondary-button', '.delete-button', '.tab', '.filter-chip', '.filter-select', '.search-input', '.check-label', 'a.symbol-link', 'a.back-link', '.secondary-nav a', '.candidate-rank.candidate-rank-button']) {
    check(phone.includes(selector) && /var\(--touch-target\)/.test(phone), `640px and below: ${selector} gets --touch-target`)
  }
  for (const selector of ['.navbar-brand', '.navbar .navbar-toggle', '.navbar-search .input', '.nav-suggest-option']) {
    check(menu.includes(`${selector} {`) && menu.includes('min-height: var(--touch-target)'), `860px and below: ${selector} gets --touch-target`)
  }
}

// ---- AC-3: back to a list asks nothing again, on the URL's own query keys ----
type Call = { url: string; resolve: (body: unknown, version?: string) => void }
function fakeApi() {
  const calls: Call[] = []
  const realFetch = globalThis.fetch
  globalThis.fetch = ((input: RequestInfo | URL) => new Promise<Response>((resolve) => {
    calls.push({
      url: String(input),
      resolve: (body, version) => resolve({
        ok: true, status: 200,
        headers: { get: (name: string) => (name.toLowerCase() === 'x-data-version' ? version ?? null : null) },
        json: async () => body, text: async () => JSON.stringify(body),
      } as unknown as Response),
    })
  })) as typeof fetch
  return { calls, restore: () => { globalThis.fetch = realFetch } }
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 0))
const settle = async () => { for (let i = 0; i < 5; i++) await tick() }

async function backKeepsList() {
  const api = fakeApi()
  const client = createAppQueryClient()
  client.setDefaultOptions({ queries: { ...client.getDefaultOptions().queries, gcTime: Infinity } })
  const m = createReturnMemory()
  try {
    // The directory with a filter, a sort and page 2, as the URL has them.
    const url = { key: 'list', pathname: '/stocks', search: '?type=etf&sort=close_desc&page=2', hash: '' }
    m.visit(url, 'PUSH')
    const list = new QueryObserver(client, stockDirectoryQuery(stockDirectoryFromSearch(params(url.search))))
    const leave = list.subscribe(() => undefined)
    await settle()
    check(api.calls.length === 1 && api.calls[0].url.endsWith('/stocks?page=2&page_size=30&instrument_type=etf&sort=close_desc'), `the list asks once with its URL's filters: ${api.calls.map((call) => call.url).join(', ')}`)
    api.calls[0].resolve(directoryPage(['0050', '0056']), 'v1')
    await settle()
    // Scrolled down, a card's link opens the stock page: the list unmounts.
    m.scrolled(960)
    m.activated('/stocks/TWSE/0056')
    leave()
    m.visit({ key: 'stock', pathname: '/stocks/TWSE/0056', search: '', hash: '' }, 'PUSH')
    // Back: the same URL gives the same state, hence the same key; the rows are there at once and nothing is asked.
    const action = m.visit(url, 'POP')
    const again = new QueryObserver(client, stockDirectoryQuery(stockDirectoryFromSearch(params(url.search))))
    const shown = (again.getCurrentResult().data as ReturnType<typeof directoryPage> | undefined)?.items.map((item) => item.symbol)
    const leaveAgain = again.subscribe(() => undefined)
    await settle()
    check(api.calls.length === 1, `back to the list asks nothing again: ${api.calls.map((call) => call.url).join(', ')}`)
    check(JSON.stringify(shown) === '["0050","0056"]', `back to the list shows its rows at once: ${JSON.stringify(shown)}`)
    check(action.kind === 'restore' && action.y === 960 && action.focusHref === '/stocks/TWSE/0056', `back to the list restores the scroll and the focus: ${JSON.stringify(action)}`)
    leaveAgain()
    // 我的追蹤 with a search and a view: back within its 30 seconds asks nothing again either.
    const watchSearch = '?q=91&view=all'
    const watchQuery = actionsFirstPageQuery(actionRequestFilters(actionFiltersFromSearch(params(watchSearch))))
    const watch = new QueryObserver(client, watchQuery)
    const leaveWatch = watch.subscribe(() => undefined)
    await settle()
    check(api.calls.length === 2 && api.calls[1].url.includes('/actions?') && api.calls[1].url.includes('q=91') && api.calls[1].url.includes('view=all'), `我的追蹤 asks once with its URL's filters: ${api.calls.map((call) => call.url).join(', ')}`)
    api.calls[1].resolve({ items: [], summary: {}, meta: {} })
    await settle()
    leaveWatch()
    const watchAgain = new QueryObserver(client, actionsFirstPageQuery(actionRequestFilters(actionFiltersFromSearch(params(watchSearch)))))
    const leaveWatchAgain = watchAgain.subscribe(() => undefined)
    await settle()
    check(api.calls.length === 2, `back to 我的追蹤 asks nothing again: ${api.calls.map((call) => call.url).join(', ')}`)
    leaveWatchAgain()
  } finally {
    api.restore()
    client.clear()
  }
}

urlState()
memory()
touchRules()

// Driven (and awaited) by scripts/ci-test.cjs, so the next suite's fake fetch never runs while these wait on theirs.
export async function runMobileNavChecks(): Promise<number> {
  await keyboardPath()
  await backKeepsList()
  if (failures.length) throw new Error(`${failures.length} of ${checks} mobile navigation checks failed:\n- ${failures.join('\n- ')}`)
  console.log(`mobile navigation ${checks} checks passed`)
  return checks
}
