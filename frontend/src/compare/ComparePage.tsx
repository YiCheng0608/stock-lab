import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError, getCompare, getInstrumentSuggestions } from '../api'
import { Card, EmptyState, RetryButton, Skeleton } from '../components/ui'
import { suggestionPath } from '../search'
import {
  ADD_LABEL,
  BASE_DATE_LABEL,
  CLEAR_COMPARE_LABEL,
  COMPARE_EYEBROW,
  COMPARE_MAX,
  COMPARE_MIN,
  COMPARE_TITLE,
  NOT_RECOMMENDATION,
  addToComparePath,
  baseDateOptions,
  baseDateShiftText,
  clearRecentCompare,
  compareCountText,
  comparePath,
  parseStockKeys,
  rememberOpenedCompare,
  removeFromComparePath,
  selectedBaseDate,
  stockKeyText,
  validAsOf,
  type StockKey,
} from './compare'
import { CompareTable } from './CompareTable'
import { COMPARE_CARRY_AS_OF_PARAM, COMPARE_CARRY_PARAM, useRecentCompare } from './AddToCompare'
import '../styles/compare.css'

// The directory with this comparison (and its base date) carried, so each row's 「加入比較」 adds to it and the way
// back keeps the base date.
export function directoryPickPath(keys: readonly StockKey[], asOf?: string | null): string {
  if (!keys.length) return '/stocks'
  const base = asOf ? `&${COMPARE_CARRY_AS_OF_PARAM}=${encodeURIComponent(asOf)}` : ''
  return `/stocks?${COMPARE_CARRY_PARAM}=${keys.map(stockKeyText).join(',')}${base}`
}

export const COMPARE_LOADING_LABEL = '比較資料載入中…'
export const COMPARE_ERROR_TEXT = '資料暫時無法載入。'
export const COMPARE_BAD_REQUEST_TEXT = '網址裡的股票或基準日格式不對，無法比較。'
export const LATEST_LINK_TEXT = '改看最新資料'

// A typed code: the suggestion whose symbol is the code (the first, when both exchanges list it), else the only one.
export function pickSuggestion<T extends StockKey>(code: string, items: readonly T[]): T | null {
  const wanted = code.trim().toUpperCase()
  return items.find((item) => item.symbol.toUpperCase() === wanted) ?? (items.length === 1 ? items[0] : null)
}

// Add a stock by its code, from the compare page itself (the entries on the other pages start or extend the URL).
function AddStockForm({ keys, asOf }: { keys: readonly StockKey[]; asOf: string }) {
  const navigate = useNavigate()
  const [draft, setDraft] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const full = keys.length >= COMPARE_MAX
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const path = suggestionPath(draft)
    if (!path || full) return
    setBusy(true)
    setMessage(null)
    try {
      const found = pickSuggestion(draft, await getInstrumentSuggestions(path, new AbortController().signal))
      if (!found) setMessage(`找不到代號「${draft.trim()}」。`)
      else {
        setDraft('')
        navigate(addToComparePath(found, keys, asOf || null))
      }
    } catch {
      setMessage(COMPARE_ERROR_TEXT)
    } finally {
      setBusy(false)
    }
  }
  return <form className="inline-form compare-add" onSubmit={(event) => void submit(event)}>
    <input className="input" aria-label="加入比較的代號" placeholder={full ? `已達 ${COMPARE_MAX} 檔上限` : '輸入代號，例如 2330'} value={draft} disabled={full} onChange={(event) => setDraft(event.target.value)} />
    <button type="submit" className="btn btn-secondary btn-sm" disabled={full || busy || !draft.trim()}>{busy ? '查詢中…' : ADD_LABEL}</button>
    {message && <span className="small-note compare-add-message" role="status">{message}</span>}
  </form>
}

// /compare (Issue 1670): 2～5 stocks on one base date. The stocks and the base date are the URL's (?stocks=…&as_of=…);
// opening it makes it the comparison this browser remembers for 「加入比較」 (Issue 1725); nothing is stored on the server.
export function ComparePage() {
  const [params] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const recent = useRecentCompare()
  useEffect(() => rememberOpenedCompare(location.search), [location.search])
  const keys = parseStockKeys(params.get('stocks'))
  const asOf = params.get('as_of') ?? ''
  const badAsOf = asOf !== '' && !validAsOf(asOf)
  const ready = keys.length >= COMPARE_MIN && !badAsOf
  const query = useQuery({
    queryKey: ['compare', keys.map(stockKeyText).join(','), asOf],
    queryFn: ({ signal }) => getCompare(keys.map(stockKeyText), asOf || undefined, { signal }),
    enabled: ready,
    placeholderData: keepPreviousData,
  })
  const data = query.data
  const shift = data ? baseDateShiftText(data) : null
  // Removing the last stock ends the comparison: nothing is left to add to.
  const remove = (key: StockKey) => {
    const path = removeFromComparePath(key, keys, asOf || null)
    if (keys.length <= 1) clearRecentCompare()
    navigate(path)
  }
  const clear = () => {
    clearRecentCompare()
    navigate(comparePath([]))
  }
  return <div className="page compare-page">
    <section className="page-title">
      <div className="page-title-row"><h1>比較</h1></div>
      <p className="small-note">{NOT_RECOMMENDATION}</p>
    </section>
    <Card className="compare-card" eyebrow={COMPARE_EYEBROW} title={COMPARE_TITLE}>
      <div className="filter-row compare-controls">
        <AddStockForm keys={keys} asOf={asOf} />
        {keys.length < COMPARE_MAX && <Link className="text-link compare-browse" to={directoryPickPath(keys, asOf || null)}>從個股目錄挑選</Link>}
        {data && ready && <label className="compare-base-date">
          <span>{BASE_DATE_LABEL}</span>
          <select className="filter-select" aria-label={BASE_DATE_LABEL} value={selectedBaseDate(data)} onChange={(event) => navigate(comparePath(keys, event.target.value || null))}>
            {baseDateOptions(data).map((option) => <option key={option.value || 'latest'} value={option.value}>{option.label}</option>)}
          </select>
        </label>}
        <span className="small-note compare-count">{compareCountText(keys.length)}</span>
        {(keys.length > 0 || recent) && <button type="button" className="btn btn-ghost btn-sm compare-clear" onClick={clear}>{CLEAR_COMPARE_LABEL}</button>}
      </div>
      {shift && <p className="small-note compare-shift">{shift}</p>}
      {badAsOf || (query.error instanceof ApiError && query.error.status === 422 && !data)
        ? <EmptyState
            title={COMPARE_BAD_REQUEST_TEXT}
            reason={badAsOf ? `基準日「${asOf}」不是日期。` : undefined}
            action={<Link className="text-link" to={comparePath(keys)}>{LATEST_LINK_TEXT}</Link>}
          />
        : !ready
        ? keys.length > 0 && <ul className="compare-pending">{keys.map((key) => <li key={stockKeyText(key)}>{key.symbol}<button type="button" className="btn btn-ghost btn-sm" onClick={() => remove(key)}>移除</button></li>)}</ul>
        : query.isLoading
          ? <Skeleton lines={8} label={COMPARE_LOADING_LABEL} />
          : query.error && !data
            ? <EmptyState title={COMPARE_ERROR_TEXT} action={<RetryButton onRetry={() => void query.refetch()} label="重試載入這頁的資料" />} />
            : data && <CompareTable data={data} onRemove={remove} />}
    </Card>
  </div>
}
