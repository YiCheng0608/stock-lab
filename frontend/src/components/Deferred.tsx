import { Component, Suspense, lazy, useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react'

import { Button, EmptyState, RetryButton } from './ui'

// Code loaded when it is needed (Issue 1666): a route's page or a chart is its own script, so the home page does not
// download the stock page or ECharts. Rules: docs/spec/api_cache.md 前端.

export const CODE_FAILED_TITLE = '頁面程式暫時無法載入'
export const CODE_FAILED_REASON = '網路中斷或程式已更新'
export const RELOAD_PAGE_LABEL = '重新載入整頁'
export const RENDER_FAILED_TITLE = '這一區暫時無法顯示'
export const RENDER_FAILED_REASON = '畫面發生錯誤'

// A component whose code loads on first render. Once loaded (or after `preload`), it renders at once, without Suspense.
// A failed load shows the empty state with a retry that loads it again. After a second failure of the same script (a
// release removed the old file name, so asking again never works) the button reloads the whole page. Code that loaded
// but threw while drawing says so, and its retry draws again.
export type Deferred<P> = ComponentType<P> & { preload: () => Promise<ComponentType<P>> }

export function deferredComponent<P extends object>(load: () => Promise<ComponentType<P>>, fallback: ReactNode, label = '頁面'): Deferred<P> {
  let loaded: ComponentType<P> | null = null
  let pending: Promise<ComponentType<P>> | null = null
  let failures = 0
  const preload = () => {
    pending ??= load().then((component) => (loaded = component), (error: unknown) => {
      pending = null
      failures += 1
      throw error
    })
    return pending
  }
  // Typed as the component it stands for (React's LazyExoticComponent does not carry a generic P through).
  const makeLazy = () => lazy(() => preload().then((component) => ({ default: component }))) as unknown as ComponentType<P>
  let Lazy = makeLazy()
  function DeferredComponent(props: P) {
    const [attempt, setAttempt] = useState(0)
    // Decided once per mount, so the tree never switches (and the page never remounts) when the code arrives.
    const [direct] = useState(() => loaded)
    if (direct) {
      const Loaded = direct
      return <Loaded {...props} />
    }
    const retry = () => {
      if (!loaded) Lazy = makeLazy()
      setAttempt((count) => count + 1)
    }
    const failure = (): Failure => (loaded ? 'render' : failures >= 2 ? 'reload' : 'code')
    return (
      <LoadBoundary key={attempt} label={label} onRetry={retry} failure={failure}>
        <Suspense fallback={fallback}><Lazy {...props} /></Suspense>
      </LoadBoundary>
    )
  }
  return Object.assign(DeferredComponent, { preload })
}

// code: the script did not load; reload: it failed twice, ask the whole page again; render: it loaded and threw.
export type Failure = 'code' | 'reload' | 'render'

export function FailedDeferred({ failure, label, onRetry, onReload = () => window.location.reload() }: { failure: Failure; label: string; onRetry: () => void; onReload?: () => void }) {
  if (failure === 'render') {
    return <EmptyState title={RENDER_FAILED_TITLE} reason={RENDER_FAILED_REASON} action={<RetryButton onRetry={onRetry} label={`重試顯示${label}`} />} />
  }
  const action = failure === 'reload'
    ? <Button size="sm" className="retry-button" onClick={onReload}>{RELOAD_PAGE_LABEL}</Button>
    : <RetryButton onRetry={onRetry} label={`重試載入${label}`} />
  return <EmptyState title={CODE_FAILED_TITLE} reason={CODE_FAILED_REASON} action={action} />
}

class LoadBoundary extends Component<{ children: ReactNode; label: string; onRetry: () => void; failure: () => Failure }, { failed: Failure | null }> {
  state: { failed: Failure | null } = { failed: null }

  static getDerivedStateFromError() {
    return { failed: 'code' as Failure }
  }

  componentDidCatch() {
    // Which kind is known only after the load settled: read it once, here.
    this.setState({ failed: this.props.failure() })
  }

  render() {
    if (!this.state.failed) return this.props.children
    return <FailedDeferred failure={this.state.failed} label={this.props.label} onRetry={this.props.onRetry} />
  }
}

// Renders `children` once its place comes within `margin` of the viewport (Issue 1666: a chart below the fold neither
// downloads its code nor asks for its bars before). Without IntersectionObserver (an old browser) it renders at once;
// a server render (the tests) draws the placeholder.
export function WhenVisible({ children, placeholder, margin = '200px' }: { children: ReactNode; placeholder: ReactNode; margin?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    if (visible) return
    const element = ref.current
    if (!element || typeof IntersectionObserver === 'undefined') {
      setVisible(true)
      return
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setVisible(true)
        observer.disconnect()
      }
    }, { rootMargin: margin })
    observer.observe(element)
    return () => observer.disconnect()
  }, [visible, margin])
  return visible ? <>{children}</> : <div ref={ref} className="deferred-slot">{placeholder}</div>
}
