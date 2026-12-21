import { useSyncExternalStore } from 'react'
import { Link, useLocation } from 'react-router-dom'

import type { Column } from '../components/ui'
import {
  ADD_LABEL,
  COMPARE_MAX,
  addToComparePath,
  comparePath,
  entryCompare,
  parseRecentCompare,
  parseStockKeys,
  readRecentCompareRaw,
  stockKeyText,
  subscribeRecentCompare,
  type RecentCompare,
} from './compare'

// The comparison a page was opened for: the compare page's 「從個股目錄挑選」 opens the directory as /stocks?compare=…,
// so each row's entry adds to it. The URL and this browser hold it, never the server (Issue 1670, 1725).
export const COMPARE_CARRY_PARAM = 'compare'
// The comparison's base date, carried with it so the way back keeps it.
export const COMPARE_CARRY_AS_OF_PARAM = 'compare_as_of'

export function carriedCompareKeys(search: string): ReturnType<typeof parseStockKeys> {
  return parseStockKeys(new URLSearchParams(search).get(COMPARE_CARRY_PARAM))
}

export function carriedCompareAsOf(search: string): string | null {
  return new URLSearchParams(search).get(COMPARE_CARRY_AS_OF_PARAM) || null
}

// The comparison this browser remembers (Issue 1725), kept current when the compare page or another tab changes it.
export function useRecentCompare(): RecentCompare | null {
  const raw = useSyncExternalStore(subscribeRecentCompare, readRecentCompareRaw, readRecentCompareRaw)
  return parseRecentCompare(raw)
}

// 「加入比較」 on a stock (list row, stock page header, and the directory while picking; Issue 1670): opens /compare
// with this stock added to the comparison the page carries, else the one this browser remembers (Issue 1725), else a
// new one. pickOnly: drawn only while the page carries a comparison (the directory), so the directory is unchanged
// otherwise.
export function AddToCompareLink({ exchange, symbol, pickOnly = false, className }: { exchange: string; symbol: string; pickOnly?: boolean; className?: string }) {
  const location = useLocation()
  const recent = useRecentCompare()
  const carried = carriedCompareKeys(location.search)
  if (pickOnly && !carried.length) return null
  const { keys, asOf } = entryCompare({ keys: carried, asOf: carriedCompareAsOf(location.search) }, recent)
  const stock = { exchange, symbol }
  const added = keys.some((key) => stockKeyText(key) === stockKeyText(stock))
  // A full comparison takes no sixth stock: said, not a link that changes nothing.
  if (!added && keys.length >= COMPARE_MAX) return <span className={['compare-entry', 'compare-entry-full', className].filter(Boolean).join(' ')} data-compare-entry={stockKeyText(stock)}>{`已滿 ${COMPARE_MAX} 檔`}</span>
  return <Link
    className={['compare-entry', className].filter(Boolean).join(' ')}
    to={addToComparePath(stock, keys, asOf)}
    data-compare-entry={stockKeyText(stock)}
    aria-label={`${ADD_LABEL} ${symbol}`}
  >{added ? '已在比較' : ADD_LABEL}</Link>
}

// The directory's table while picking (?compare=…): one more column of entries; otherwise the columns as they are.
export function withCompareColumn<T extends { instrument?: { exchange: string; symbol: string } | null; exchange?: string; symbol?: string }>(
  columns: ReadonlyArray<Column<T>>,
  comparing: string | null | undefined,
): ReadonlyArray<Column<T>> {
  if (!parseStockKeys(comparing).length) return columns
  return [...columns, {
    key: 'compare',
    header: '比較',
    cell: (row) => {
      const instrument = row.instrument ?? row
      return instrument.exchange && instrument.symbol ? <AddToCompareLink exchange={instrument.exchange} symbol={instrument.symbol} pickOnly /> : null
    },
  }]
}

// The directory's line while picking: how many are chosen and the way back to the comparison.
export function ComparePickBanner() {
  const location = useLocation()
  const keys = carriedCompareKeys(location.search)
  if (!keys.length) return null
  return <p className="small-note compare-pick-banner" role="status">
    挑選要比較的股票：已選 {keys.length} 檔（最多 {COMPARE_MAX} 檔）{' '}
    <Link className="text-link" to={comparePath(keys, carriedCompareAsOf(location.search))}>回到比較</Link>
  </p>
}
