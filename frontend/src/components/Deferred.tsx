import { Component, Suspense, lazy, useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react'

import { EmptyState, RetryButton } from './ui'

// Code loaded when it is needed (Issue 1666): a route's page or a chart is its own script, so the home page does not
// download the stock page or ECharts. Rules: docs/spec/api_cache.md 前端.

export const CODE_FAILED_TITLE = '頁面程式暫時無法載入'
export const CODE_FAILED_REASON = '網路中斷或程式已更新'

// A component whose code loads on first render. Once loaded (or after `preload`), it renders at once, without Suspense.
// A failed load shows the empty state with a retry that loads it again (not a reload of the whole page).
export type Deferred<P> = ComponentType<P> & { preload: () => Promise<ComponentType<P>> }

export function deferredComponent<P extends object>(load: () => Promise<ComponentType<P>>, fallback: ReactNode, label = '頁面'): Deferred<P> {
  let loaded: ComponentType<P> | null = null
  let pending: Promise<ComponentType<P>> | null = null
  const preload = () => {
    pending ??= load().then((component) => (loaded = component), (error: unknown) => {
      pending = null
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
      Lazy = makeLazy()
      setAttempt((count) => count + 1)
    }
    return (
      <LoadBoundary key={attempt} label={label} onRetry={retry}>
        <Suspense fallback={fallback}><Lazy {...props} /></Suspense>
      </LoadBoundary>
    )
  }
  return Object.assign(DeferredComponent, { preload })
}

class LoadBoundary extends Component<{ children: ReactNode; label: string; onRetry: () => void }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    if (!this.state.failed) return this.props.children
    return <EmptyState title={CODE_FAILED_TITLE} reason={CODE_FAILED_REASON} action={<RetryButton onRetry={this.props.onRetry} label={`重試載入${this.props.label}`} />} />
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
