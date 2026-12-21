import { QueryClient, type Query } from '@tanstack/react-query'

import { onDataVersion, onPersonalWrite } from './api'

// The front end's cache keyed the API's way (Issue 1666, docs/spec/api_cache.md). The API marks every shared answer with
// X-Data-Version (data date, program version, writes); while that version stays, a page those routes answer is not asked
// for again (a revisit, the back button) for SHARED_STALE_MS. When a response carries another version (the daily wrote, a
// new release, a saved holding), every cached page is marked stale and the ones on screen are fetched again; the navbar's
// data date is asked again on every page change (Shell), so a new version is seen even when no shared page is fetched.
// Every other query (personal pages, news, theme details) and an API that sends no version (cache off) keep 30 seconds.

export const DEFAULT_STALE_MS = 30_000
export const SHARED_STALE_MS = 10 * 60_000
export const GC_MS = 30 * 60_000

// Query key roots answered by the API's SHARED_ROUTES (they carry X-Data-Version): only these stay fresh while it stays.
export const VERSIONED_QUERY_ROOTS: ReadonlySet<string> = new Set([
  'home-summary', 'stocks', 'stock-bars', 'theme-board', 'theme-heat', 'candidates', 'mainstream', 'h2', 'x4', 'glossary', 'compare',
  'workbench-flow', 'workbench-hot-stocks',
])
// Of those, the ones whose answer carries fields derived from holdings, plans or the watchlist (the API's
// PERSONAL_FIELD_ROUTES): marked stale after every write of ours.
export const PERSONAL_FIELD_QUERY_ROOTS: ReadonlySet<string> = new Set(['stocks', 'candidates'])
// The navbar's data date is the probe: short-lived, so a later page change or a focus learns of a new version.
const PROBE_ROOTS: ReadonlySet<string> = new Set(['data-date'])
const PROBE_KEY = ['data-date'] as const

export function queryRoot(query: Pick<Query, 'queryKey'>): string {
  const root = query.queryKey[0]
  return typeof root === 'string' ? root : ''
}

// invalidatedAt: when a version change last refetched the screen (Date.now()).
export type DataVersionState = { version: string | null; invalidatedAt?: number }
// While the daily writes, the version moves with every commit. A change within this long of the last refetch only marks
// pages stale (the next mount or focus reads them), so refetches never chase the writes in a loop.
export const REFETCH_INTERVAL_MS = 30_000

export function staleTimeFor(state: DataVersionState) {
  return (query: Query): number => {
    const root = queryRoot(query)
    if (!state.version || PROBE_ROOTS.has(root) || !VERSIONED_QUERY_ROOTS.has(root)) return DEFAULT_STALE_MS
    return SHARED_STALE_MS
  }
}

// A version change marks every page stale; the ones on screen refetch (at most once per REFETCH_INTERVAL_MS). Requests in
// flight are left alone (refetching them would cancel and repeat them on every commit of a daily); one computed before
// the write brings old data, which the next page change's probe or a focus corrects. Returns whether the screen refetched.
export function noteDataVersion(client: QueryClient, state: DataVersionState, version: string, now = Date.now()): boolean {
  const previous = state.version
  state.version = version
  if (previous === null || previous === version) return false
  const refetch = state.invalidatedAt === undefined || now - state.invalidatedAt >= REFETCH_INTERVAL_MS
  if (refetch) state.invalidatedAt = now
  void client.invalidateQueries({ predicate: (query) => query.state.fetchStatus !== 'fetching', refetchType: refetch ? 'active' : 'none' })
  return refetch
}

// After a write of ours (a holding saved or deleted, a plan added or cancelled): the shared answers built partly from
// those are stale; the ones on screen refetch. The server's key moved with the write, so the refetch is a miss.
export function notePersonalWrite(client: QueryClient): Promise<void> {
  return client.invalidateQueries({ predicate: (query) => PERSONAL_FIELD_QUERY_ROOTS.has(queryRoot(query)) })
}

// On a page change: ask the data date again (the navbar's query, on screen in Shell). A new version in its answer marks
// the cached pages stale, so the page just opened from the cache refetches.
export function probeDataVersion(client: QueryClient): Promise<void> {
  return client.invalidateQueries({ queryKey: [...PROBE_KEY] })
}

export function createQueryClient(state: DataVersionState = { version: null }): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: staleTimeFor(state),
        gcTime: GC_MS,
        retry: 1,
      },
    },
  })
}

// The app's one client, wired to the API's version header.
export function createAppQueryClient(): QueryClient {
  const state: DataVersionState = { version: null }
  const client = createQueryClient(state)
  onDataVersion((version) => { noteDataVersion(client, state, version) })
  onPersonalWrite(() => { void notePersonalWrite(client) })
  return client
}
