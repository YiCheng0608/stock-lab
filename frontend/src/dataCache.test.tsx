import { QueryObserver, type QueryClient } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'

import { ErrorBox, stockDirectoryQuery, type StockDirectoryState } from './App'
import { getHomeSummary } from './api'
import { CODE_FAILED_TITLE, deferredComponent } from './components/Deferred'
import { DEFAULT_STALE_MS, REFETCH_INTERVAL_MS, SHARED_STALE_MS, createAppQueryClient, createQueryClient, noteDataVersion, staleTimeFor } from './dataCache'

// Issue 1666 AC-2 on a fake API: a filter or page left before its answer is aborted and its late answer never lands on
// the new screen; a revisit asks nothing again while the data version stays; a new version refreshes what is on screen;
// a failure says so and retries. No browser: react-query's QueryObserver is what a mounted useQuery subscribes.

const failures: string[] = []
let checks = 0
const check = (condition: boolean, message: string) => { checks++; if (!condition) failures.push(message) }

type Call = { url: string; signal: AbortSignal | undefined; resolve: (body: unknown, version?: string) => void; fail: (status: number) => void }

// A fetch whose answers the test hands out; an aborted call rejects like the browser's (unless `ignoreAbort`).
function fakeApi({ ignoreAbort = false } = {}) {
  const calls: Call[] = []
  const realFetch = globalThis.fetch
  globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((resolve, reject) => {
    const signal = init?.signal ?? undefined
    const call: Call = {
      url: String(input),
      signal,
      resolve: (body, version) => resolve({
        ok: true, status: 200,
        headers: { get: (name: string) => (name.toLowerCase() === 'x-data-version' ? version ?? null : null) },
        json: async () => body, text: async () => JSON.stringify(body),
      } as unknown as Response),
      fail: (status) => resolve({ ok: false, status, headers: { get: () => null }, json: async () => ({}), text: async () => '{"detail":"boom"}' } as unknown as Response),
    }
    if (signal && !ignoreAbort) signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    calls.push(call)
  })) as typeof fetch
  return { calls, restore: () => { globalThis.fetch = realFetch } }
}

// The app's client, without its 30-minute garbage-collection timers (they would keep the test process alive).
function testClient(): QueryClient {
  const client = createAppQueryClient()
  client.setDefaultOptions({ queries: { ...client.getDefaultOptions().queries, gcTime: Infinity } })
  return client
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0))
const settle = async () => { for (let i = 0; i < 5; i++) await tick() }
const state = (change: Partial<StockDirectoryState> = {}): StockDirectoryState => ({ search: '', page: 1, type: '', watchlist: false, sort: 'type', ...change })
const page = (symbol: string) => ({ items: [{ symbol, name: symbol, exchange: 'TWSE', instrument_type: 'stock' }], meta: { total: 1 } })
const rows = (client: QueryClient, key: StockDirectoryState) => (client.getQueryData(stockDirectoryQuery(key).queryKey) as ReturnType<typeof page> | undefined)?.items.map((row) => row.symbol)

async function filterChange(ignoreAbort: boolean) {
  const api = fakeApi({ ignoreAbort })
  const client = testClient()
  try {
    const observer = new QueryObserver(client, stockDirectoryQuery(state()))
    let shown: string[] | undefined
    const unsubscribe = observer.subscribe((result) => { shown = (result.data as ReturnType<typeof page> | undefined)?.items.map((row) => row.symbol) })
    await settle()
    check(api.calls.length === 1 && api.calls[0].url.endsWith('/stocks?page=1&page_size=30'), `the directory asks once: ${api.calls.map((call) => call.url).join(', ')}`)
    // The user picks ETF before the first answer came.
    observer.setOptions(stockDirectoryQuery(state({ type: 'etf' })))
    await settle()
    check(api.calls[0].signal?.aborted === true, `${ignoreAbort ? 'late' : 'aborting'} fetch: the old filter's request is aborted`)
    check(api.calls.length === 2 && api.calls[1].url.includes('instrument_type=etf'), `the new filter asks once: ${api.calls.map((call) => call.url).join(', ')}`)
    api.calls[1].resolve(page('0050'))
    await settle()
    // The old answer arrives anyway (a server that ignored the abort): it must not replace the ETF rows.
    api.calls[0].resolve(page('2330'))
    await settle()
    check(JSON.stringify(shown) === '["0050"]', `${ignoreAbort ? 'late' : 'aborting'} fetch: the screen keeps the new filter's rows: ${JSON.stringify(shown)}`)
    check(rows(client, state()) === undefined, `${ignoreAbort ? 'late' : 'aborting'} fetch: the old filter's late answer is not cached: ${JSON.stringify(rows(client, state()))}`)
    unsubscribe()
  } finally {
    api.restore()
    client.clear()
  }
}

async function pageChange() {
  const api = fakeApi()
  const client = testClient()
  try {
    const observer = new QueryObserver(client, stockDirectoryQuery(state()))
    const unsubscribe = observer.subscribe(() => undefined)
    await settle()
    // Another page: the directory unmounts before its answer.
    unsubscribe()
    await settle()
    check(api.calls.length === 1 && api.calls[0].signal?.aborted === true, 'leaving the page aborts its request')
  } finally {
    api.restore()
    client.clear()
  }
}

async function revisit() {
  const api = fakeApi()
  const client = testClient()
  try {
    const first = new QueryObserver(client, stockDirectoryQuery(state()))
    const leave = first.subscribe(() => undefined)
    await settle()
    api.calls[0].resolve(page('2330'), 'v1')
    await settle()
    leave()
    // The back button: the same page mounts again.
    const again = new QueryObserver(client, stockDirectoryQuery(state()))
    let shown: string[] | undefined
    const leaveAgain = again.subscribe((result) => { shown = (result.data as ReturnType<typeof page> | undefined)?.items.map((row) => row.symbol) })
    shown = (again.getCurrentResult().data as ReturnType<typeof page> | undefined)?.items.map((row) => row.symbol)
    await settle()
    check(api.calls.length === 1, `a revisit asks nothing again: ${api.calls.length} requests`)
    check(JSON.stringify(shown) === '["2330"]', `a revisit shows the cached rows at once: ${JSON.stringify(shown)}`)
    // The data version moves (the daily wrote): the page on screen asks again, once.
    const probe = new QueryObserver(client, { queryKey: ['home-summary'], queryFn: ({ signal }) => getHomeSummary({ signal }) })
    const leaveProbe = probe.subscribe(() => undefined)
    await settle()
    api.calls[1].resolve({ as_of: '2026-12-19' }, 'v2')
    await settle()
    check(api.calls.length === 3 && api.calls[2].url.endsWith('/stocks?page=1&page_size=30'), `a new data version refetches the page on screen once: ${api.calls.map((call) => call.url).join(', ')}`)
    leaveProbe()
    leaveAgain()
  } finally {
    api.restore()
    client.clear()
  }
}

async function failureAndRetry() {
  const api = fakeApi()
  const client = testClient()
  try {
    const query = stockDirectoryQuery(state())
    const failed = client.fetchQuery({ ...query, retry: false }).then(() => null, (error: unknown) => error)
    await settle()
    api.calls[0].fail(503)
    const error = await failed
    check(error instanceof Error && /503/.test(error.message), `a failed request is an error: ${String(error)}`)
    const markup = renderToStaticMarkup(<ErrorBox error={error} onRetry={() => undefined} />)
    check(markup.includes('資料暫時無法載入') && /<button[^>]*aria-label="重試載入這頁的資料"[^>]*>重試<\/button>/.test(markup), `the failure says so with a retry: ${markup}`)
    const retried = client.fetchQuery({ ...query, retry: false })
    await settle()
    api.calls[1].resolve(page('2330'))
    check((await retried).items[0].symbol === '2330' && api.calls.length === 2, 'the retry asks again and shows the rows')
  } finally {
    api.restore()
    client.clear()
  }
}

async function codeLoadRetry() {
  let attempts = 0
  const Page = () => <p>page</p>
  const Deferred = deferredComponent(async () => { attempts++; if (attempts === 1) throw new Error('chunk 404'); return Page }, <p>loading</p>)
  const first = await Deferred.preload().then(() => 'loaded', () => 'failed')
  const second = await Deferred.preload().then(() => 'loaded', () => 'failed')
  check(first === 'failed' && second === 'loaded' && attempts === 2, `a failed script load is tried again on retry: ${first}, ${second}, ${attempts}`)
  check(renderToStaticMarkup(<Deferred />) === '<p>page</p>', 'once loaded the page renders at once')
  check(CODE_FAILED_TITLE.length > 0, 'the failed-script title is set')
}

// While the daily writes, every answer may carry another version: the screen refetches at most once per interval.
function writeStorm() {
  const client = createQueryClient()
  const state = { version: null as string | null, invalidatedAt: undefined as number | undefined }
  const start = 1_000_000
  const refetched = ['v1', 'v2', 'v3', 'v4'].map((version, index) => noteDataVersion(client, state, version, start + index * 1000))
  check(JSON.stringify(refetched) === '[false,true,false,false]', `versions 1 s apart refetch once: ${JSON.stringify(refetched)}`)
  check(noteDataVersion(client, state, 'v5', start + 1000 + REFETCH_INTERVAL_MS) === true, 'a change after the interval refetches again')
  check(noteDataVersion(client, state, 'v5', start + 1000 + 2 * REFETCH_INTERVAL_MS) === false, 'the same version refetches nothing')
  client.clear()
}

function staleRules() {
  const known = { version: 'v1' }
  const unknown = { version: null }
  const query = (root: string) => ({ queryKey: [root] }) as never
  check(staleTimeFor(known)(query('stocks')) === SHARED_STALE_MS, 'shared pages stay fresh while the version stays')
  check(staleTimeFor(known)(query('home-holdings')) === DEFAULT_STALE_MS && staleTimeFor(known)(query('portfolio-subsection')) === DEFAULT_STALE_MS, 'personal pages keep 30 seconds')
  check(staleTimeFor(known)(query('data-date')) === DEFAULT_STALE_MS, 'the data-date probe keeps 30 seconds')
  check(staleTimeFor(unknown)(query('stocks')) === DEFAULT_STALE_MS, 'without a version header (cache off) every page keeps 30 seconds')
}

void (async () => {
  staleRules()
  writeStorm()
  await filterChange(false)
  await filterChange(true)
  await pageChange()
  await revisit()
  await failureAndRetry()
  await codeLoadRetry()
  if (failures.length) throw new Error(`${failures.length} of ${checks} data cache checks failed:\n- ${failures.join('\n- ')}`)
  console.log(`data cache ${checks} checks passed`)
})()
