import { QueryClient, type Query } from '@tanstack/react-query'

import { onDataVersion } from './api'

// The front end's cache keyed the API's way (Issue 1666, docs/spec/api_cache.md). The API marks every shared answer with
// X-Data-Version (data date, program version, writes); while that version stays, a page already read is not asked for
// again (a revisit, the back button) for SHARED_STALE_MS. When a response carries another version (the daily wrote, a new
// release, a saved holding), every cached page is marked stale and the ones on screen are fetched again.
// Personal pages (holdings, plans, the risk setting) and an API that sends no version (cache off) keep the 30-second rule.

export const DEFAULT_STALE_MS = 30_000
export const SHARED_STALE_MS = 10 * 60_000
export const GC_MS = 30 * 60_000

// Query key roots whose answer is personal (the API's PERSONAL_ROUTES): never kept longer than the default.
export const PERSONAL_QUERY_ROOTS: ReadonlySet<string> = new Set([
  'home-holdings', 'dashboard', 'ai-list', 'actions', 'stock', 'portfolio-subsection', 'tracking-plans', 'tracking-plan',
])
// The navbar's data date is the probe: short-lived, so a later page change or a focus learns of a new version.
const PROBE_ROOTS: ReadonlySet<string> = new Set(['data-date'])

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
    if (!state.version || PERSONAL_QUERY_ROOTS.has(root) || PROBE_ROOTS.has(root)) return DEFAULT_STALE_MS
    return SHARED_STALE_MS
  }
}

// A version change marks every page stale; the ones on screen refetch (at most once per REFETCH_INTERVAL_MS), except
// the requests in flight, which bring the new data already. Returns whether the screen was refetched.
export function noteDataVersion(client: QueryClient, state: DataVersionState, version: string, now = Date.now()): boolean {
  const previous = state.version
  state.version = version
  if (previous === null || previous === version) return false
  const refetch = state.invalidatedAt === undefined || now - state.invalidatedAt >= REFETCH_INTERVAL_MS
  if (refetch) state.invalidatedAt = now
  void client.invalidateQueries({ predicate: (query) => query.state.fetchStatus !== 'fetching', refetchType: refetch ? 'active' : 'none' })
  return refetch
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
  return client
}
