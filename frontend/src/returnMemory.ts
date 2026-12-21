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
  // `type` is how the page was reached; it matters only before the Shell's visit recorded `key` (see visit).
  previous: (key: string, type?: NavigationType) => ReturnEntry | null
  entry: (key: string) => ReturnEntry | null
  // Forget everything (a test that used the app's memory puts it back).
  reset: () => void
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
      // The same page with another query (a filter, a tab) keeps its place, also when it was pushed (its own handler
      // may have scrolled, e.g. 完整條件 → to the tabs).
      const samePage = type !== 'POP' && shown !== null && shown.path.split('?')[0] === location.pathname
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
    previous(key, type) {
      const own = entries.get(key)
      const at = (entryKey: string | null | undefined) => (entryKey == null ? null : entries.get(entryKey) ?? null)
      if (own) return at(own.previous)
      // Rendered before the Shell's visit (a child renders first), the same answer the visit will record: a push is
      // opened from the shown entry, a replace (another tab of the same page) takes the shown entry's place.
      const shown = at(current)
      return type === 'REPLACE' ? at(shown?.previous) : shown
    },
    entry: (key) => entries.get(key) ?? null,
    reset() {
      entries.clear()
      current = null
    },
  }
}

// What a restore needs of the window (useReturnMemory passes the real one; the tests a fake).
export type ReturnWindow = {
  scrollTo: (y: number) => void
  scrollY: () => number
  now: () => number
  frame: (callback: () => void) => number
  cancelFrame: (id: number) => void
  // The user's own scrolling or typing: wheel, touchstart, keydown.
  onUserInput: (listener: () => void) => () => void
  focusLink: (href: string) => void
}

// How long a restore keeps trying while the page still grows to its old height (a list not in the cache loads first).
export const RESTORE_MS = 3000

// Carries out a visit's action: to the top, or back to the old place, frame by frame until the page is tall enough or
// RESTORE_MS passed, then the focus on the link used. The user scrolling or typing first wins. Returns the cancel.
export function applyReturn(action: ReturnAction, win: ReturnWindow): () => void {
  if (action.kind === 'top') win.scrollTo(0)
  if (action.kind !== 'restore') return () => undefined
  const { y, focusHref } = action
  const started = win.now()
  let frame = 0
  let stopped = false
  let unlisten = () => undefined as void
  const stop = () => {
    stopped = true
    win.cancelFrame(frame)
    unlisten()
  }
  unlisten = win.onUserInput(stop)
  const attempt = () => {
    if (stopped) return
    win.scrollTo(y)
    if (Math.abs(win.scrollY() - y) <= 1 || win.now() - started > RESTORE_MS) {
      stop()
      if (focusHref) win.focusLink(focusHref)
      return
    }
    frame = win.frame(attempt)
  }
  attempt()
  return stop
}

// The lists a stock page offers to go back to (DESIGN_SYSTEM §4 返回保留): path prefix → its name in 「← 回到{name}」.
export const RETURN_LISTS: ReadonlyArray<{ match: (pathname: string) => boolean; label: string }> = [
  { match: (pathname) => pathname === '/stocks', label: '個股' },
  { match: (pathname) => pathname === '/watch', label: '我的追蹤' },
  { match: (pathname) => pathname === '/', label: '今日名單' },
  { match: (pathname) => pathname === '/themes' || pathname.startsWith('/themes/'), label: '族群' },
  { match: (pathname) => pathname === '/market', label: '大盤' },
  { match: (pathname) => pathname === '/news', label: '新聞' },
  { match: (pathname) => pathname === '/workbench', label: '選股工作台' },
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
