import { useEffect, useLayoutEffect } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

import { applyReturn, createReturnMemory, returnTarget } from '../returnMemory'
import type { ReturnWindow } from '../returnMemory'

// The app's one memory (Issue 1667): the Shell feeds it, the stock page's back link reads it.
export const appReturnMemory = createReturnMemory()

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

const USER_INPUT = ['wheel', 'touchstart', 'keydown'] as const
const browserWindow = (): ReturnWindow => ({
  scrollTo: (y) => window.scrollTo(0, y),
  scrollY: () => window.scrollY,
  now: () => Date.now(),
  frame: (callback) => window.requestAnimationFrame(callback),
  cancelFrame: (id) => window.cancelAnimationFrame(id),
  onUserInput: (listener) => {
    for (const name of USER_INPUT) window.addEventListener(name, listener, { passive: true })
    return () => { for (const name of USER_INPUT) window.removeEventListener(name, listener) }
  },
  focusLink,
})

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
    return applyReturn(action, browserWindow())
  }, [location.key]) // eslint-disable-line react-hooks/exhaustive-deps
}

// The stock page's 「← 回到{列表}」: the list it was opened from, by the browser's back, else /stocks.
export function useReturnTarget() {
  const location = useLocation()
  const type = useNavigationType()
  return returnTarget(appReturnMemory.previous(location.key, type))
}
