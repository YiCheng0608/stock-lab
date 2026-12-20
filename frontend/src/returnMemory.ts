/**
 * Back to a list as it was (Issue 1667, DESIGN_SYSTEM §4 返回保留, docs/spec/api_cache.md 前端).
 *
 * The filters, sort, tabs and page of a list are in its URL, so the back button mounts the list with the same query
 * keys and the data cache (dataCache.ts) answers without a request. This module remembers, per history entry (the
 * router's location.key), where the window was scrolled and which link was used to leave, and tells the Shell what to
 * do on each location change: a back or forward (POP) puts the scroll and focus back, a link (PUSH) opens at the top
 * (or at its #anchor), a filter change (REPLACE on the same path) leaves the scroll alone.
 *
 * Kept free of React and the DOM so the regression modules can drive it under Node.
 */
export type NavigationType = 'POP' | 'PUSH' | 'REPLACE'

// What the Shell does after a location change: scroll to `y` (POP) or to the top (`top`), focus the link `focusHref`.
export type ReturnAction =
  | { kind: 'restore'; y: number; focusHref: string | null }
  | { kind: 'top' }
  | { kind: 'anchor' }
  | { kind: 'keep' }

export type ReturnEntry = { key: string; path: string; previous: string | null; y: number; focusHref: string | null }

export type ReturnMemory = {
  // A location was shown (the Shell calls it once per location change, the first render included).
  visit: (location: { key: string; pathname: string; search: string; hash: string }, type: NavigationType) => ReturnAction
  // The window scrolled while `key` was shown.
  scrolled: (y: number) => void
  // A link (its href) or a control was activated: it is the place to come back to on the shown entry.
  activated: (href: string | null) => void
  // The entry a page was opened from (null when unknown, e.g. after a reload or for the first page).
  previous: (key: string) => ReturnEntry | null
  entry: (key: string) => ReturnEntry | null
}

// At most this many entries are kept; the oldest go first (a long session does not grow without end).
export const RETURN_MEMORY_LIMIT = 200

export function createReturnMemory(limit = RETURN_MEMORY_LIMIT): ReturnMemory {
  const entries = new Map<string, ReturnEntry>()
  let current: string | null = null
  const remember = (entry: ReturnEntry) => {
    entries.delete(entry.key)
    entries.set(entry.key, entry)
    while (entries.size > limit) entries.delete(entries.keys().next().value as string)
  }
  return {
    visit(location, type) {
      const path = location.pathname + location.search
      const shown = current === null ? null : entries.get(current) ?? null
      if (current === location.key && shown) return { kind: 'keep' }
      const known = entries.get(location.key)
      if (type === 'POP' && known) {
        current = location.key
        known.path = path
        return { kind: 'restore', y: known.y, focusHref: known.focusHref }
      }
      const previous = type === 'REPLACE' ? shown?.previous ?? null : shown?.key ?? null
      // A replace keeps the entry's place: the same page with other filters keeps its scroll.
      const samePage = type === 'REPLACE' && shown !== null && shown.path.split('?')[0] === location.pathname
      remember({ key: location.key, path, previous, y: samePage && shown ? shown.y : 0, focusHref: null })
      current = location.key
      if (type === 'POP') return { kind: 'keep' } // an entry from before a reload: the browser's own place
      if (samePage) return { kind: 'keep' }
      return location.hash ? { kind: 'anchor' } : { kind: 'top' }
    },
    scrolled(y) {
      const shown = current === null ? undefined : entries.get(current)
      if (shown) shown.y = Math.max(0, Math.round(y))
    },
    activated(href) {
      const shown = current === null ? undefined : entries.get(current)
      if (shown) shown.focusHref = href
    },
    previous(key) {
      const own = entries.get(key)
      // Rendered before the Shell's visit (a child renders first): the page is being opened from the shown entry.
      if (!own) return current === null ? null : entries.get(current) ?? null
      return own.previous === null ? null : entries.get(own.previous) ?? null
    },
    entry: (key) => entries.get(key) ?? null,
  }
}

// The lists a stock page offers to go back to (DESIGN_SYSTEM §4 返回保留): path prefix → its name in 「← 回到{name}」.
export const RETURN_LISTS: ReadonlyArray<{ match: (pathname: string) => boolean; label: string }> = [
  { match: (pathname) => pathname === '/stocks', label: '個股' },
  { match: (pathname) => pathname === '/watch', label: '我的追蹤' },
  { match: (pathname) => pathname === '/', label: '今日名單' },
  { match: (pathname) => pathname === '/themes' || pathname.startsWith('/themes/'), label: '族群' },
  { match: (pathname) => pathname === '/market', label: '大盤' },
  { match: (pathname) => pathname === '/news', label: '新聞' },
]

export const DEFAULT_RETURN = { path: '/stocks', label: '個股', back: false } as const

// The stock page's back link: the list it was opened from (going back there is the browser's back, so the list keeps
// its scroll and focus), else the stock directory as before.
export function returnTarget(previous: Pick<ReturnEntry, 'path'> | null): { path: string; label: string; back: boolean } {
  if (!previous) return DEFAULT_RETURN
  const pathname = previous.path.split('?')[0]
  const list = RETURN_LISTS.find((item) => item.match(pathname))
  return list ? { path: previous.path, label: list.label, back: true } : DEFAULT_RETURN
}

export const returnLinkText = (label: string) => `← 回到${label}`
