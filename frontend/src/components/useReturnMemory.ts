import { useEffect, useLayoutEffect } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

import { createReturnMemory, returnTarget } from '../returnMemory'
import type { ReturnAction } from '../returnMemory'

// The app's one memory (Issue 1667): the Shell feeds it, the stock page's back link reads it.
export const appReturnMemory = createReturnMemory()

// How long a restore keeps trying while the page still grows to its old height (a list not in the cache loads first).
const RESTORE_MS = 3000

const canUseDom = () => typeof window !== 'undefined' && typeof document !== 'undefined'
// A server render (the tests) has no layout; useLayoutEffect would only warn there.
const useBeforePaint = canUseDom() ? useLayoutEffect : useEffect

// The shown link with that href (a phone hides the desktop table that has the same links).
function focusLink(href: string) {
  const main = document.querySelector('main') ?? document
  const link = Array.from(main.querySelectorAll<HTMLAnchorElement>('a[href]')).find((anchor) => anchor.getAttribute('href') === href && anchor.getClientRects().length > 0)
  // Only when nothing else took the focus meanwhile (the navbar search keeps its own).
  if (link && (document.activeElement === null || document.activeElement === document.body)) link.focus({ preventScroll: true })
}

function apply(action: ReturnAction) {
  if (action.kind === 'top') window.scrollTo(0, 0)
  if (action.kind !== 'restore') return () => undefined
  const { y, focusHref } = action
  const started = Date.now()
  let frame = 0
  let stopped = false
  const stop = () => {
    stopped = true
    window.cancelAnimationFrame(frame)
    for (const name of ['wheel', 'touchstart', 'keydown'] as const) window.removeEventListener(name, stop)
  }
  // The user scrolling or typing first wins over the restore.
  for (const name of ['wheel', 'touchstart', 'keydown'] as const) window.addEventListener(name, stop, { passive: true })
  const attempt = () => {
    if (stopped) return
    window.scrollTo(0, y)
    if (Math.abs(window.scrollY - y) <= 1 || Date.now() - started > RESTORE_MS) {
      stop()
      if (focusHref) focusLink(focusHref)
      return
    }
    frame = window.requestAnimationFrame(attempt)
  }
  attempt()
  return stop
}

// Shell: scroll and focus per history entry (returnMemory.ts). The browser's own restore is off while the app runs,
// since it fires before a list has drawn.
export function useReturnMemory() {
  const location = useLocation()
  const type = useNavigationType()
  useEffect(() => {
    if (!canUseDom() || !('scrollRestoration' in window.history)) return undefined
    const before = window.history.scrollRestoration
    window.history.scrollRestoration = 'manual'
    let frame = 0
    const onScroll = () => {
      window.cancelAnimationFrame(frame)
      frame = window.requestAnimationFrame(() => appReturnMemory.scrolled(window.scrollY))
    }
    // The link (or the focused control) a page is left from, by mouse, touch or Enter.
    const onActivate = (event: Event) => {
      const target = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (event.type === 'keydown' && (event as KeyboardEvent).key !== 'Enter') return
      appReturnMemory.activated(target?.getAttribute('href') ?? null)
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    document.addEventListener('click', onActivate, true)
    document.addEventListener('keydown', onActivate, true)
    return () => {
      window.history.scrollRestoration = before
      window.cancelAnimationFrame(frame)
      window.removeEventListener('scroll', onScroll)
      document.removeEventListener('click', onActivate, true)
      document.removeEventListener('keydown', onActivate, true)
    }
  }, [])
  useBeforePaint(() => {
    const action = appReturnMemory.visit(location, type)
    if (!canUseDom()) return undefined
    return apply(action)
  }, [location.key]) // eslint-disable-line react-hooks/exhaustive-deps
}

// The stock page's 「← 回到{列表}」: the list it was opened from, by the browser's back, else /stocks.
export function useReturnTarget() {
  const location = useLocation()
  return returnTarget(appReturnMemory.previous(location.key))
}
