import { useEffect, useRef, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router-dom'

import { getDataDate } from '../api'
import { probeDataVersion } from '../dataCache'
import type { DataDate } from '../types'
import { Navbar } from './Navbar'
import { PageDateContext } from './pageDate'
import { useReturnMemory } from './useReturnMemory'

export function Shell({ children }: { children: ReactNode }) {
  // The data date alone (Issue 601): every page shows it, so it must not cost the whole dashboard.
  const dataDate = useQuery<DataDate>({ queryKey: ['data-date'], queryFn: ({ signal }) => getDataDate({ signal }) })
  useVersionProbe()
  // Issue 1667: back to a list puts its scroll and focus back; a link opens at the top.
  useReturnMemory()
  const day = dataDate.data?.as_of?.slice(0, 10) ?? null
  // The page date the cards compare with (#661): only a loaded date; loading, failed or none leaves every date shown.
  const pageDate = !dataDate.isLoading && !dataDate.isError ? day : null
  return (
    <div className="app-shell">
      <Navbar dataDate={day} dataDateLoading={dataDate.isLoading} dataDateError={dataDate.isError} />
      <main className="container"><PageDateContext.Provider value={pageDate}>{children}</PageDateContext.Provider></main>
      <footer className="container site-footer">
        {/* Issue 729: data labels only; how to read the pages stays in the Issues. */}
        <span>僅使用官方資料</span>
        {/* One entry (Issue 631): news, the research pages and the glossary are listed on /system. */}
        <nav className="secondary-nav" aria-label="次要工具">
          <Link to="/system">系統</Link>
        </nav>
      </footer>
    </div>
  )
}

// Issue 1666: on every page change ask the data date again, so a page opened from the cache learns of a new data version
// (dataCache.ts). Not on the first render: the query is asked then anyway.
function useVersionProbe() {
  const client = useQueryClient()
  const { pathname } = useLocation()
  const shown = useRef(pathname)
  useEffect(() => {
    if (shown.current === pathname) return
    shown.current = pathname
    void probeDataVersion(client)
  }, [client, pathname])
}
